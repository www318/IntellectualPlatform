"""手动验收脚本：文档级 ACL + 高风险工具审批。

在 API 容器里运行（进程内访问 app、直连数据库建同租户第二个用户）：

    docker exec -e PYTHONPATH=/app -w /app ipx-api-2 \
        python /app/scripts/check_acl_and_approval.py

输出每条断言 PASS/FAIL，最后一行为汇总，退出码 0 表示全部通过。
脚本会在开发库里留下一个随机后缀的测试租户，可安全重复执行。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.request
import uuid

from fastapi.testclient import TestClient

from services.api import database, identity
from services.api.main import app

client = TestClient(app)
failures: list[str] = []


def expect(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"   ({detail})" if detail else ""))
    if not ok:
        failures.append(label)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def put_object(upload_url: str, content: bytes, content_type: str, sha256: str) -> None:
    """Upload through the internal endpoint: the presigned URL targets the
    browser-facing host, which is not reachable from inside the API container."""
    from urllib.parse import unquote, urlsplit

    from services.api import object_storage

    path = unquote(urlsplit(upload_url).path)
    bucket = object_storage.bucket_name()
    key = path.split(f"/{bucket}/", 1)[-1]
    # `complete` re-reads the object and compares this metadata, so it must be
    # sent exactly like the browser's presigned PUT does.
    object_storage.internal_client().put_object(
        Bucket=bucket, Key=key, Body=content, ContentType=content_type,
        Metadata={"sha256": sha256.lower()},
    )


def wait_document(token: str, kb_id: str, document_id: str, timeout: float = 90.0) -> str:
    deadline = time.time() + timeout
    status = "unknown"
    while time.time() < deadline:
        rows = client.get(f"/api/knowledge-bases/{kb_id}/documents", headers=bearer(token)).json()
        for row in rows:
            if row["id"] == document_id:
                status = row["status"]
                if status in {"indexed", "failed"}:
                    return status
        time.sleep(1.5)
    return status


def register_tenant(prefix: str) -> tuple[str, str, str]:
    stamp = f"{prefix}-{uuid.uuid4().hex[:8]}"
    response = client.post(
        "/api/auth/register",
        json={
            "tenant_name": f"ACL {stamp}",
            "name": "Owner",
            "email": f"owner-{stamp}@example.test",
            "password": "Passw0rd!2345",
        },
    )
    body = response.json()
    assert response.status_code == 201, body
    return body["access_token"], body["user"]["tenant_id"], body.get("tenant_slug", "")


def add_admin(tenant: str, email: str) -> tuple[str, str]:
    """第二个人（同租户管理员）；平台目前没有邀请接口，直接落库。"""
    db = database.connect(tenant)
    try:
        role = db.execute("SELECT id FROM roles WHERE tenant_id=? AND name='admin'", (tenant,)).fetchone()
        user_id = str(uuid.uuid4())
        # The password is unusable on purpose: this account only exists to prove
        # cross-user rules (ACL visibility, four-eyes approval). Tokens come from
        # the identity service's internal endpoint, exactly like a worker's.
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (user_id, tenant, email, "Second Admin", "!"),
        )
        db.execute(
            "INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)",
            (tenant, user_id, role["id"]),
        )
        db.commit()
    finally:
        db.close()
    token, _ = identity.service_token(tenant, user_id)
    return user_id, token


# ---------------------------------------------------------------- ACL

def check_document_acl() -> None:
    print("\n=== 1. 文档级 ACL ===")
    owner_token, tenant, _ = register_tenant("acl")
    guest_id, guest_token = add_admin(tenant, f"guest-{uuid.uuid4().hex[:6]}@example.test")

    kb = client.post("/api/knowledge-bases", headers=bearer(owner_token), json={"name": "ACL 验收库"}).json()
    kb_id = kb["id"]

    content = ("ZEBRA-4471 差旅报销上限为 800 元，超出部分需部门负责人审批。\n" * 12).encode()
    checksum = hashlib.sha256(content).hexdigest()
    signed = client.post(
        f"/api/knowledge-bases/{kb_id}/uploads/presign",
        headers=bearer(owner_token),
        json={"filename": "acl-check.txt", "media_type": "text/plain",
              "byte_size": len(content), "sha256": checksum},
    ).json()

    put_object(signed["upload_url"], content, "text/plain", checksum)
    client.post(f"/api/documents/{signed['document_id']}/complete", headers=bearer(owner_token))

    document_id = signed["document_id"]
    status = wait_document(owner_token, kb_id, document_id)
    expect("文档完成索引", status == "indexed", f"status={status}")
    if status != "indexed":
        return

    question = "ZEBRA-4471 的差旅报销上限是多少？"

    baseline = client.post(f"/api/knowledge-bases/{kb_id}/agent",
                           headers=bearer(owner_token), json={"question": question}).json()
    expect("设置 ACL 前：owner 能检索到内容",
           len(baseline.get("citations") or []) >= 1,
           f"citations={len(baseline.get('citations') or [])}")

    acl = client.put(
        f"/api/documents/{document_id}/acl",
        headers=bearer(owner_token),
        json={"entries": [{"subject_type": "user", "subject_id": guest_id, "permission": "read"}]},
    )
    expect("ACL 写入接口可用", acl.status_code in (200, 204), f"status={acl.status_code}")

    after = client.post(f"/api/knowledge-bases/{kb_id}/agent",
                        headers=bearer(owner_token), json={"question": question}).json()
    expect("设置 ACL 后：owner 检索不到内容", len(after.get("citations") or []) == 0,
           f"citations={len(after.get('citations') or [])}")

    allowed = client.post(f"/api/knowledge-bases/{kb_id}/agent",
                          headers=bearer(guest_token), json={"question": question}).json()
    expect("设置 ACL 后：被授权用户能检索到内容", len(allowed.get("citations") or []) >= 1,
           f"citations={len(allowed.get('citations') or [])}")

    cleared = client.put(f"/api/documents/{document_id}/acl",
                         headers=bearer(owner_token), json={"entries": []})
    reopened = client.post(f"/api/knowledge-bases/{kb_id}/agent",
                           headers=bearer(owner_token), json={"question": question}).json()
    expect("清空 ACL 后恢复租户可见",
           cleared.status_code in (200, 204) and len(reopened.get("citations") or []) >= 1,
           f"citations={len(reopened.get('citations') or [])}")


# ---------------------------------------------------------------- approval

def check_tool_approval() -> None:
    print("\n=== 2. 高风险工具审批 ===")
    mcp_token_env = "IPX_MCP_TOKEN_DEMO"
    if not os.getenv(mcp_token_env):
        expect("API 容器注入了远端 MCP 凭据", False, f"{mcp_token_env} 未设置")
        return

    owner_token, tenant, _ = register_tenant("approve")
    _, approver_token = add_admin(tenant, f"approver-{uuid.uuid4().hex[:6]}@example.test")

    kb = client.post("/api/knowledge-bases", headers=bearer(owner_token), json={"name": "审批验收库"}).json()
    server = client.post(
        "/api/mcp/servers",
        headers=bearer(owner_token),
        json={"name": f"crm-{uuid.uuid4().hex[:6]}", "endpoint_url": "http://ipx-crm-demo:8201/mcp",
              "auth_env": mcp_token_env},
    )
    expect("注册远端 MCP 服务器", server.status_code == 201, f"status={server.status_code} {server.text[:80]}")
    if server.status_code != 201:
        return

    tools = client.get("/api/tools", headers=bearer(owner_token)).json()
    lookup = next((tool for tool in tools if tool["remote_name"] == "crm_customer_lookup"), None)
    report = next((tool for tool in tools if tool["remote_name"] == "crm_customer_report"), None)
    expect("发现 crm_customer_lookup / crm_customer_report", lookup is not None and report is not None)
    if not lookup or not report:
        return

    # 只读查询不应触发审批，否则一次问答要批两次。
    db = database.connect(tenant)
    try:
        db.execute("UPDATE tool_definitions SET risk_level='LOW' WHERE id=?", (lookup["tool_id"],))
        db.commit()
    finally:
        db.close()

    agent = client.post(
        "/api/agents",
        headers=bearer(owner_token),
        json={"name": "审批验收 Agent", "description": "e2e",
              "tool_ids": [lookup["tool_id"], report["tool_id"]]},
    ).json()
    binding = client.put(
        f"/api/agents/{agent['id']}/tools/{report['tool_id']}",
        headers=bearer(owner_token),
        json={"enabled": True, "requires_approval": True},
    )
    expect("绑定工具并要求审批", binding.status_code == 200, f"status={binding.status_code}")

    run = client.post(
        f"/api/knowledge-bases/{kb['id']}/agent",
        headers=bearer(owner_token),
        json={"question": "给 C-10086 生成一份经营分析报告", "agent_id": agent["id"]},
    ).json()
    expect("高风险工具触发暂停", run.get("status") == "waiting_approval",
           f"status={run.get('status')} approval={run.get('approval_id')}")
    approval_id = run.get("approval_id")
    if not approval_id:
        return

    self_approve = client.post(f"/api/tool-approvals/{approval_id}/decision",
                               headers=bearer(owner_token),
                               json={"decision": "approved", "reason": "self"})
    expect("发起人不能自己批准", 400 <= self_approve.status_code < 500,
           f"status={self_approve.status_code}")

    decision = client.post(f"/api/tool-approvals/{approval_id}/decision",
                           headers=bearer(approver_token),
                           json={"decision": "approved", "reason": "another admin"})
    expect("另一位管理员可以批准", decision.status_code in (200, 201),
           f"status={decision.status_code} {decision.text[:80]}")

    final: dict = {}
    deadline = time.time() + 90
    while time.time() < deadline:
        response = client.get(f"/api/agent/runs/{run['run_id']}", headers=bearer(owner_token))
        if response.status_code == 200:
            final = response.json()
            if final.get("status") in {"completed", "failed", "rejected", "expired"}:
                break
        time.sleep(1.5)
    expect("审批后 run 完成", final.get("status") == "completed",
           f"status={final.get('status')} error={(final.get('error') or '')[:60]}")
    expect("答案包含工具产出", "C-10086" in (final.get("answer") or ""),
           (final.get("answer") or "")[:60])


def main() -> int:
    print(f"目标: {os.getenv('IPX_DATABASE_URL', '')[:32]}…")
    check_document_acl()
    check_tool_approval()
    print("\n=== 汇总 ===")
    if failures:
        print(f"{len(failures)} 项失败:")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""插件平台端到端主链（PLG-13）：在 API 容器内跑完整验收流程。

必须在 API 容器内运行（照 capacity-smoke 的 exec api 模式）：安装任务由
本脚本直接抽（worker.process_one），Gateway 派发是进程内联，插件子进程
需要镜像里的 packages/plugin_sdk 与 examples/ 示例包。

用法::

    make plugin-e2e
    # 或
    docker compose -f deployments/compose/compose.yaml exec -T api \
        python - < scripts/e2e_plugin_flow.py

覆盖：非法 manifest 400 → 注册 → 版本+digest → 安装 job 202 轮询 succeeded
（ProcessRuntime 真起 acme-cost-guard）→ 配置（secret 缺失报错、回显脱敏）
→ 工具同步 → Gateway 派发落 tool_executions+span → deny hook 阻断 →
市场提交/审核/发布 → 停止/启动 → 卸载清理 → 非管理员 403。
跨租户矩阵见 tests/test_plugin_e2e_api.py。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import sys
import time
import uuid
import zipfile
from pathlib import Path

import httpx

# 先于 worker/supervisor 的单例初始化：与 plugin-worker 服务保持同一数据目录。
os.environ.setdefault("IPX_PLUGIN_DATA_DIR", "/app/data/plugins")
os.environ.setdefault("PYTHONPATH", "/app")

BASE = os.getenv("IPX_PLUGIN_E2E_API", "http://api:8000")
EXAMPLE_DIR = Path("/app/examples/plugins/python/acme-cost-guard")
PLUGIN_KEY = "acme.cost-guard"
ARTIFACT = "acme.cost-guard-1.0.0.zip"
SECRET_NAME = "E2E_COST_TOKEN"

_step = 0


def step(text: str) -> None:
    global _step
    _step += 1
    print(f"[{_step:02d}] {text}", flush=True)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(f"E2E 失败：{message}")


def request(client: httpx.Client, method: str, path: str, **kwargs) -> dict:
    response = client.request(method, path, **kwargs)
    if response.status_code >= 400:
        raise RuntimeError(
            f"{method} {path} → HTTP {response.status_code}: "
            f"{response.text[:300]}",
        )
    return response.json() if response.content else {}


def expect_status(client: httpx.Client, method: str, path: str,
                  status: int, **kwargs) -> httpx.Response:
    response = client.request(method, path, **kwargs)
    require(
        response.status_code == status,
        f"{method} {path} → {response.status_code} (expect {status}): "
        f"{response.text[:200]}",
    )
    return response


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def claims_of(token: str) -> dict:
    """只解码不验签（本进程与 API 共享 IPX_JWT_SECRET，够用）。"""
    payload = token.split(".")[1]
    padding = "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload + padding))


def mint_token(user_id: str, tenant_id: str) -> str:
    """与 Java identity 同形的 HS256 token（给非管理员用）。"""
    secret = os.getenv("IPX_JWT_SECRET") or os.getenv("IPX_SECRET_KEY")
    if not secret:
        raise RuntimeError("IPX_JWT_SECRET must be set to mint an e2e token")
    header = _b64url(json.dumps(
        {"alg": "HS256", "typ": "JWT"}, separators=(",", ":"),
    ).encode())
    now = int(time.time())
    payload = _b64url(json.dumps({
        "sub": user_id,
        "tenant_id": tenant_id,
        "email": f"{user_id}@example.test",
        "roles": [],
        "permissions": [],
        "iat": now,
        "exp": now + 3600,
    }, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}"
    signature = _b64url(hmac.new(
        secret.encode(), signing_input.encode(), hashlib.sha256,
    ).digest())
    return f"{signing_input}.{signature}"


def wait_job(client: httpx.Client, headers: dict, tenant_id: str,
             job_id: str, *, expect: str = "succeeded") -> dict:
    """轮询任务到终态；期间顺手抽队列（没有外部 worker 也能推进）。"""
    from services.plugin_platform import worker

    deadline = time.time() + 120
    while time.time() < deadline:
        try:
            worker.process_one(tenant_id)
        except Exception:  # noqa: BLE001 - 可能已被外部 worker 抢走
            pass
        job = request(client, "GET", f"/api/plugins/jobs/{job_id}",
                      headers=headers)
        if job["status"] in ("succeeded", "failed", "cancelled"):
            require(
                job["status"] == expect,
                f"job {job_id} → {job['status']} error={job.get('error')}",
            )
            return job
        time.sleep(0.5)
    raise RuntimeError(f"job {job_id} 超时未结束")


def make_artifact() -> Path:
    data_dir = Path(os.environ["IPX_PLUGIN_DATA_DIR"])
    data_dir.mkdir(parents=True, exist_ok=True)
    archive_path = data_dir / ARTIFACT
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(EXAMPLE_DIR.iterdir()):
            if item.is_file():
                archive.write(item, arcname=item.name)
    return archive_path


def main() -> int:
    from packages.plugin_spec import PluginPackageManifest
    from services.api import database
    from services.plugin_platform import gateway, supervisor as supervisor_mod

    manifest_json = json.loads(
        (EXAMPLE_DIR / "ipx-plugin.json").read_text(encoding="utf-8"),
    )

    with httpx.Client(base_url=BASE, timeout=60.0) as client:
        step("注册租户拿管理员 token")
        registered = request(client, "POST", "/api/auth/register", json={
            "tenant_name": f"plugin-e2e-{uuid.uuid4().hex[:8]}",
            "name": "Plugin E2E Admin",
            "email": f"plugin-e2e-{uuid.uuid4().hex[:8]}@example.test",
            "password": "plugin-e2e-password-123",
        })
        token = registered["access_token"]
        claims = claims_of(token)
        tenant_id = claims["tenant_id"]
        headers = {"Authorization": f"Bearer {token}"}

        step("非管理员 403（直插无角色用户 + 自铸 token）")
        peer_id = str(uuid.uuid4())
        db = database.connect(tenant_id)
        try:
            db.execute(
                "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
                "VALUES(?,?,'plugin-e2e-peer@example.test','Peer','h')",
                (peer_id, tenant_id),
            )
            db.commit()
        finally:
            db.close()
        peer_headers = {"Authorization": f"Bearer {mint_token(peer_id, tenant_id)}"}
        expect_status(
            client, "POST", "/api/plugins", 403, headers=peer_headers,
            json={"key": "acme.peer", "name": "Peer", "version": "1.0.0",
                  "kind": "product"},
        )

        step("注册插件（合法声明）")
        created = request(client, "POST", "/api/plugins", headers=headers, json={
            "key": PLUGIN_KEY,
            "name": "Acme Cost Guard",
            "version": "1.0.0",
            "kind": "product",
            "description": manifest_json["description"],
            "permissions": manifest_json["permissions"],
            "hooks": manifest_json["hooks"],
        })
        plugin_id = created["id"]
        require(created["state"] == "registered", "初始状态应为 registered")

        step("非法 manifest → 400")
        expect_status(
            client, "POST", f"/api/plugins/{plugin_id}/versions", 400,
            headers=headers,
            json={"manifest": dict(manifest_json, key="Bad Key!")},
        )

        step("打包示例包 + 登记版本（digest 与 WP1 校验层一致）")
        make_artifact()
        version = request(
            client, "POST", f"/api/plugins/{plugin_id}/versions",
            headers=headers,
            json={"manifest": manifest_json, "source": "upload",
                  "artifact_ref": ARTIFACT},
        )
        require(
            version["digest"] == PluginPackageManifest.from_dict(manifest_json).digest(),
            "digest 与清单规范化摘要不一致",
        )

        step("安装 job：202 → 轮询 succeeded（ProcessRuntime 真起插件）")
        accepted = request(
            client, "POST", f"/api/plugins/{plugin_id}/install",
            headers=headers, params={"idempotency_key": "flow-install-1"},
        )
        wait_job(client, headers, tenant_id, accepted["job_id"])
        detail = request(client, "GET", f"/api/plugins/{plugin_id}",
                         headers=headers)
        require(detail["current_version"]["status"] == "installed",
                "版本未进入 installed")
        runtime = request(client, "GET", f"/api/plugins/{plugin_id}/runtime",
                          headers=headers)
        require(runtime["instance"] and runtime["instance"]["state"] == "ready",
                f"安装挂接未拉起 runtime：{runtime}")
        package_dir = Path(os.environ["IPX_PLUGIN_DATA_DIR"]) / PLUGIN_KEY / "1.0.0"
        require((package_dir / "main.py").exists(), "安装包未解压")

        step("配置：secret 引用 + 缺失报错 + 回显脱敏 + 非法引用 400")
        configured = request(
            client, "PUT", f"/api/plugins/{plugin_id}/config",
            headers=headers,
            json={"values": {"budget": 1.0, "currency": "USD",
                             "api_token": {"$secret": SECRET_NAME}}},
        )
        require(configured["missing_secrets"] == [SECRET_NAME],
                f"缺失 secret 未报出：{configured.get('missing_secrets')}")
        require(
            configured["values"]["api_token"] == {"$secret": SECRET_NAME, "$set": False},
            "回显未降级为 $secret/$set",
        )
        expect_status(
            client, "PUT", f"/api/plugins/{plugin_id}/config", 400,
            headers=headers,
            json={"values": {"api_token": {"$secret": "not-a-valid-name"}}},
        )

        step("工具同步：3 个能力进目录")
        synced = request(client, "POST",
                         f"/api/plugins/{plugin_id}/tools/sync", headers=headers)
        require(synced["count"] == 3 and
                "acme.cost-guard.estimate" in synced["tools"],
                f"同步结果异常：{synced}")

        step("重启实例吃进新配置（config 文件在 start 时写入）")
        restarted = request(
            client, "POST", f"/api/plugins/{plugin_id}/runtime/restart",
            headers=headers, params={"idempotency_key": "flow-restart-1"},
        )
        wait_job(client, headers, tenant_id, restarted["job_id"])
        runtime = request(client, "GET", f"/api/plugins/{plugin_id}/runtime",
                          headers=headers)
        require(runtime["instance"]["state"] == "ready", "重启后未 ready")

        step("Gateway 派发：estimate 落 tool_executions + span + 用量")
        gw = gateway.PluginCapabilityGateway(supervisor_mod.get_supervisor())
        result = asyncio.run(gw.dispatch(
            tenant_id=tenant_id, tool="acme.cost-guard.estimate",
            arguments={"model": "acme-mini", "prompt_tokens": 1_000_000,
                       "completion_tokens": 0},
            actor="e2e-script",
        ))
        require(result.get("estimated_cost_usd") == 0.15,
                f"估算成本异常：{result}")
        require(result.get("currency") == "USD", "配置未生效（currency）")
        usage = request(client, "GET", f"/api/plugins/{plugin_id}/usage",
                        headers=headers)
        require(usage["calls"] >= 1 and usage["errors"] == 0,
                f"用量聚合异常：{usage}")
        require(usage["recent_traces"], "span 未落或未聚合进 recent_traces")

        step("deny hook 阻断（预算 1.0）")
        denied = asyncio.run(gw.invoke_hook(
            tenant_id=tenant_id, plugin_id=plugin_id,
            event="tool.pre_invoke",
            payload={"tool": "acme.cost-guard.estimate", "estimated_cost": 5.0},
        ))
        require(denied.get("effect") == "deny",
                f"超预算未拒绝：{denied}")
        allowed = asyncio.run(gw.invoke_hook(
            tenant_id=tenant_id, plugin_id=plugin_id,
            event="tool.pre_invoke",
            payload={"tool": "acme.cost-guard.estimate", "estimated_cost": 0.5},
        ))
        require(allowed.get("effect") == "allow", f"未超预算被误拒：{allowed}")

        step("安全审计可查（install/config/sync 动作落 audit_logs）")
        db = database.connect(tenant_id)
        try:
            actions = {
                row["action"]
                for row in db.execute(
                    "SELECT DISTINCT action FROM audit_logs "
                    "WHERE tenant_id=? AND action LIKE ?",
                    (tenant_id, "plugin.%"),
                ).fetchall()
            }
        finally:
            db.close()
        for expected in ("plugin.install.requested", "plugin.config.update",
                         "plugin.tools.sync"):
            require(expected in actions, f"缺少审计动作 {expected}")

        step("市场：提交 → 审核 → 发布 → 目录可见 → 非管理员 403")
        submission = request(
            client, "POST", "/api/plugin-marketplace/submissions",
            headers=headers,
            json={"plugin_id": plugin_id, "version_id": version["id"],
                  "note": "flow release"},
        )
        request(
            client, "POST",
            f"/api/plugin-marketplace/submissions/{submission['id']}/decision",
            headers=headers, json={"decision": "approved", "note": "lgtm"},
        )
        request(
            client, "POST",
            f"/api/plugin-marketplace/submissions/{submission['id']}/publish",
            headers=headers, params={"visibility": "public"},
        )
        listings = request(client, "GET", "/api/plugin-marketplace/listings",
                           headers=headers)
        mine = [item for item in listings if item["plugin_id"] == plugin_id]
        require(
            len(mine) == 1 and mine[0]["title"] == "Acme Cost Guard"
            and mine[0]["visibility"] == "public" and mine[0]["published"],
            f"目录未见本次发布的 listing：{listings}",
        )
        expect_status(
            client, "POST", "/api/plugin-marketplace/submissions", 403,
            headers=peer_headers, json={"plugin_id": plugin_id},
        )

        step("停止 → 启动")
        stopped = request(client, "POST",
                          f"/api/plugins/{plugin_id}/runtime/stop",
                          headers=headers)
        wait_job(client, headers, tenant_id, stopped["job_id"])
        runtime = request(client, "GET", f"/api/plugins/{plugin_id}/runtime",
                          headers=headers)
        require(runtime["instance"]["state"] == "stopped", "停止失败")
        started = request(client, "POST",
                          f"/api/plugins/{plugin_id}/runtime/start",
                          headers=headers)
        wait_job(client, headers, tenant_id, started["job_id"])
        runtime = request(client, "GET", f"/api/plugins/{plugin_id}/runtime",
                          headers=headers)
        require(runtime["instance"]["state"] == "ready", "启动失败")

        step("卸载清理：版本 revoked、目录删除、实例停止")
        uninstalled = request(client, "POST",
                              f"/api/plugins/{plugin_id}/uninstall",
                              headers=headers)
        wait_job(client, headers, tenant_id, uninstalled["job_id"])
        versions = request(client, "GET",
                           f"/api/plugins/{plugin_id}/versions",
                           headers=headers)
        by_id = {item["id"]: item for item in versions}
        require(by_id[version["id"]]["status"] == "revoked", "版本未吊销")
        require(not package_dir.exists(), "卸载未清理插件目录")
        detail = request(client, "GET", f"/api/plugins/{plugin_id}",
                         headers=headers)
        require(detail["state"] == "uninstalled", "状态未到 uninstalled")

        step("非管理员 403 复核（安装面）")
        expect_status(client, "POST", f"/api/plugins/{plugin_id}/install", 403,
                      headers=peer_headers)

    print("插件平台 E2E 主链全部通过", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # noqa: BLE001 - 顶层统一失败输出
        print(f"E2E FAILED: {error}", file=sys.stderr, flush=True)
        sys.exit(1)

"""E2E-05c：受控 Worktree Apply 的计划与执行单元测试。

不调用真实设备，全部用 monkeypatch 模拟 device 工具，验证：
* 授权校验（动作/指纹/digest 一致性）；
* 计划生成（冲突检测、SHA-256、already_applied 识别）；
* 执行幂等（同 request_hash 复用）；
* 失败留痕（partial/failed 状态）。
"""
from __future__ import annotations

import json
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from fixtures.change_review import (
    create_agent,
    create_decision,
    create_finding,
    create_run,
    create_session,
    new_tenant,
    tenant_db,
)
from services.api import database
from services.api.main import app
from services.change_review.delivery import apply as delivery_apply
from services.change_review.delivery import repository, service
from services.change_review.validator.service import run_decision_validation
from testlib import issue_token

DIFF = (
    "diff --git a/src/auth.py b/src/auth.py\n"
    "index 476c917..b0e765b 100644\n"
    "--- a/src/auth.py\n"
    "+++ b/src/auth.py\n"
    "@@ -1,3 +1,3 @@\n"
    " def auth(user):\n"
    "-    old()\n"
    "+    verify(user)\n"
    "     return 1\n"
)


def _headers(account: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _clean_scenario(db, tenant_id: str, diff: str = DIFF, path: str = "src/auth.py") -> dict:
    """无阻断项：MEDIUM 已确认 + 已验证，一个 digest 文件。"""
    session_id, digest_id = create_session(
        db, tenant_id, files=[{"path": path, "status": "modified", "diff": diff}]
    )
    run_id = create_run(db, tenant_id, session_id)
    finding_id = create_finding(
        db, tenant_id, session_id, path=path, severity="MEDIUM"
    )
    decision_id = create_decision(
        db,
        tenant_id,
        session_id,
        run_id,
        finding_id,
        severity="MEDIUM",
        evidence=[{"file_path": path, "quote": "verify(user)"}],
    )
    db.commit()
    run_decision_validation(db, tenant_id, session_id, decision_id)
    db.commit()
    return {
        "session_id": session_id,
        "digest_id": digest_id,
        "run_id": run_id,
        "decision_id": decision_id,
    }


def _grant(db, tenant_id: str, session_id: str, account: dict) -> str:
    """让门禁 ready，然后 APPROVE，返回授权 ID。"""
    with TestClient(app) as client:
        response = client.get(
            f"/api/change-reviews/sessions/{session_id}/delivery-gate",
            headers=_headers(account),
        )
        assert response.status_code == 200, response.text
        gate = response.json()
        assert gate["ready"] is True
        approved = client.post(
            f"/api/change-reviews/sessions/{session_id}/delivery-gate/authorizations",
            headers=_headers(account),
            json={
                "action": "APPROVE",
                "reason": "所有验证已通过，交付",
                "expectedFingerprint": gate["fingerprint"],
            },
        )
        assert approved.status_code == 200, approved.text
        return approved.json()["authorization"]["id"]


def _target(db, tenant_id: str, account: dict, worktree_status: str = "ready", device_status: str = "active") -> str:
    """构造一个可用于 Apply 的 Worktree（依赖 projects / tasks / project_workspaces / devices / agent_worktrees）。"""
    project_id = str(uuid4())
    repo_id = str(uuid4())
    workspace_id = str(uuid4())
    task_id = str(uuid4())
    device_id = str(uuid4())
    worktree_id = str(uuid4())
    git_root = f"/tmp/ipx-test-{uuid4().hex[:8]}"
    db.execute(
        "INSERT INTO projects(id,tenant_id,name,slug,status) VALUES(?,?,?,?,?)",
        (
            project_id,
            tenant_id,
            f"Apply Project {uuid4().hex[:6]}",
            f"apply-{uuid4().hex[:8]}",
            "active",
        ),
    )
    db.execute(
        "INSERT INTO project_repositories(id,tenant_id,project_id,repository_identity,status) "
        "VALUES(?,?,?,?,?)",
        (repo_id, tenant_id, project_id, f"repo-{uuid4().hex[:6]}", "active"),
    )
    db.execute(
        "INSERT INTO project_workspaces(id,tenant_id,project_id,repository_id,device_id,"
        "local_path,git_root,branch,status) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            workspace_id,
            tenant_id,
            project_id,
            repo_id,
            device_id,
            f"{git_root}-ws",
            git_root,
            "main",
            "active",
        ),
    )
    db.execute(
        "INSERT INTO devices(id,tenant_id,name,platform,status,workspace,created_by) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            device_id,
            tenant_id,
            f"device-{uuid4().hex[:6]}",
            "macos",
            device_status,
            f"{git_root}-ws",
            account["user"]["id"],
        ),
    )
    db.execute(
        "INSERT INTO tasks(id,tenant_id,project_id,title,files_scope,created_by) "
        "VALUES(?,?,?,?,?::jsonb,?)",
        (
            task_id,
            tenant_id,
            project_id,
            "Apply target",
            json.dumps(
                {
                    "allowed_paths": ["src/**", "tests/**"],
                    "denied_paths": [],
                    "read_permissions": True,
                    "write_permissions": True,
                    "delete_permissions": False,
                }
            ),
            account["user"]["id"],
        ),
    )
    db.execute(
        "INSERT INTO agent_worktrees(id,tenant_id,project_id,repository_id,workspace_id,task_id,"
        "device_id,branch,path,base_commit,status) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            worktree_id,
            tenant_id,
            project_id,
            repo_id,
            workspace_id,
            task_id,
            device_id,
            f"ipx/apply-{uuid4().hex[:6]}",
            git_root,
            "0" * 40,
            worktree_status,
        ),
    )
    db.commit()
    return worktree_id


def test_parse_unified_diff_extracts_hunks():
    parsed = delivery_apply.parse_unified_diff(DIFF)
    assert len(parsed.hunks) == 1
    assert parsed.added_only is False
    assert parsed.additions == 1
    assert parsed.deletions == 1
    assert "old()" in parsed.hunks[0].old
    assert "verify(user)" in parsed.hunks[0].new


def test_parse_rejects_truncated_hunk():
    bad = DIFF.replace("@@ -1,3 +1,3 @@", "@@ -1,3 +1,99 @@")
    with pytest.raises(delivery_apply.DiffError) as exc:
        delivery_apply.parse_unified_diff(bad)
    assert exc.value.code == "DIFF_INCOMPLETE"


def test_apply_hunks_replaces_exact_match():
    content = "def auth(user):\n    old()\n    return 1\n"
    updated, code = delivery_apply.apply_hunks(content, delivery_apply.parse_unified_diff(DIFF).hunks)
    assert code is None
    assert "old()" not in updated
    assert "verify(user)" in updated


def test_apply_hunks_reports_mismatch():
    content = "def auth(user):\n    different()\n    return 1\n"
    updated, code = delivery_apply.apply_hunks(content, delivery_apply.parse_unified_diff(DIFF).hunks)
    assert updated is None
    assert code == "HUNK_MISMATCH"


def test_build_plan_rejects_when_no_authorization():
    account = new_tenant("Apply NoAuth")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
        worktree_id = _target(db, tenant_id, account)
    finally:
        db.close()
    with TestClient(app) as client:
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply/plan",
            headers=_headers(account),
            json={"worktreeId": worktree_id},
        )
        assert response.status_code == 200, response.text
        plan = response.json()
        assert plan["ready"] is False
        assert plan["summary"]["conflicts"] >= 1


def test_execute_rejects_superseded_authorization():
    account = new_tenant("Apply Superseded")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
        worktree_id = _target(db, tenant_id, account)
        old_auth = _grant(db, tenant_id, data["session_id"], account)
    finally:
        db.close()
    with TestClient(app) as client:
        # 用 API 再提交一条 REJECT，让旧 APPROVE 不再是最新授权
        gate = client.get(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-gate",
            headers=_headers(account),
        ).json()
        client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-gate/authorizations",
            headers=_headers(account),
            json={
                "action": "REJECT",
                "reason": "重新评估后决定不交付",
                "expectedFingerprint": gate["fingerprint"],
            },
        )
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply/plan",
            headers=_headers(account),
            json={"worktreeId": worktree_id},
        )
        assert response.status_code == 200, response.text
        plan = response.json()
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply",
            headers=_headers(account),
            json={
                "authorizationId": old_auth,
                "worktreeId": worktree_id,
                "planHash": plan["planHash"],
            },
        )
        assert response.status_code == 409, response.text
        assert "已被更新的记录替换" in response.json()["detail"]["message"]


def test_execute_requires_fresh_gate_fingerprint():
    account = new_tenant("Apply Fingerprint")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
        worktree_id = _target(db, tenant_id, account)
        auth_id = _grant(db, tenant_id, data["session_id"], account)
        # 触发一次新 Decision，让指纹漂移
        finding_id = create_finding(
            db, tenant_id, data["session_id"], path="src/other.py", severity="MEDIUM"
        )
        decision_id = create_decision(
            db, tenant_id, data["session_id"], data["run_id"], finding_id, severity="MEDIUM"
        )
        db.commit()
        run_decision_validation(db, tenant_id, data["session_id"], decision_id)
        db.commit()
    finally:
        db.close()
    with TestClient(app) as client:
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply/plan",
            headers=_headers(account),
            json={"worktreeId": worktree_id},
        )
        assert response.status_code == 200, response.text
        plan = response.json()
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply",
            headers=_headers(account),
            json={
                "authorizationId": auth_id,
                "worktreeId": worktree_id,
                "planHash": plan["planHash"],
            },
        )
        assert response.status_code == 409, response.text
        assert "门禁状态在授权后发生变化" in response.json()["detail"]["message"]


def test_execute_rejects_plan_mismatch():
    account = new_tenant("Apply PlanMismatch")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
        worktree_id = _target(db, tenant_id, account)
        auth_id = _grant(db, tenant_id, data["session_id"], account)
    finally:
        db.close()
    with TestClient(app) as client:
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply",
            headers=_headers(account),
            json={
                "authorizationId": auth_id,
                "worktreeId": worktree_id,
                "planHash": "fake" * 16,
            },
        )
        assert response.status_code == 409, response.text
        assert "计划已变化" in response.json()["detail"]["message"]


def test_execute_succeeds_and_is_idempotent():
    account = new_tenant("Apply Success")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
        worktree_id = _target(db, tenant_id, account)
        auth_id = _grant(db, tenant_id, data["session_id"], account)
    finally:
        db.close()

    current_content = "def auth(user):\n    old()\n    return 1\n"
    written: list[str] = []

    def fake_device_call(tenant_id, device_id, execution_context, tool, arguments):
        if tool == "local_read_file":
            return {"content": current_content}
        if tool == "local_apply_patch":
            written.append(arguments["path"])
            return {"backup": f".backup-{uuid4().hex[:6]}"}
        return {}

    with patch.object(delivery_apply, "_device_call", side_effect=fake_device_call):
        with TestClient(app) as client:
            response = client.post(
                f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply/plan",
                headers=_headers(account),
                json={"worktreeId": worktree_id},
            )
            assert response.status_code == 200, response.text
            plan = response.json()
            assert plan["ready"] is True
            assert plan["summary"]["ready"] == 1

            first = client.post(
                f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply",
                headers=_headers(account),
                json={
                    "authorizationId": auth_id,
                    "worktreeId": worktree_id,
                    "planHash": plan["planHash"],
                },
            )
            assert first.status_code == 200, first.text
            body = first.json()
            assert body["apply"]["status"] == "applied"
            assert body["apply"]["appliedCount"] == 1
            assert body["apply"]["alreadyAppliedCount"] == 0

            replay = client.post(
                f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply",
                headers=_headers(account),
                json={
                    "authorizationId": auth_id,
                    "worktreeId": worktree_id,
                    "planHash": plan["planHash"],
                },
            )
            assert replay.status_code == 200, replay.text
            replay_body = replay.json()
            assert replay_body["reused"] is True
            assert replay_body["apply"]["id"] == body["apply"]["id"]

            history = client.get(
                f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply",
                headers=_headers(account),
            )
            assert history.status_code == 200, history.text
            assert history.json()["items"][0]["id"] == body["apply"]["id"]


def test_execute_records_partial_failure():
    account = new_tenant("Apply Partial")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        diff_a = "diff --git a/src/a.py b/src/a.py\nindex 111..222 100644\n--- a/src/a.py\n+++ b/src/a.py\n@@ -1,3 +1,3 @@\n def auth(user):\n-    old()\n+    verify(user)\n     return 1\n"
        diff_b = "diff --git a/src/b.py b/src/b.py\nindex 333..444 100644\n--- a/src/b.py\n+++ b/src/b.py\n@@ -1,3 +1,3 @@\n def b(user):\n-    old()\n+    verify(user)\n     return 1\n"
        session_id, digest_id = create_session(
            db,
            tenant_id,
            files=[
                {"path": "src/a.py", "status": "modified", "diff": diff_a},
                {"path": "src/b.py", "status": "modified", "diff": diff_b},
            ],
        )
        run_id = create_run(db, tenant_id, session_id)
        for path in ("src/a.py", "src/b.py"):
            finding_id = create_finding(db, tenant_id, session_id, path=path, severity="MEDIUM")
            decision_id = create_decision(
                db, tenant_id, session_id, run_id, finding_id, severity="MEDIUM"
            )
            db.commit()
            run_decision_validation(db, tenant_id, session_id, decision_id)
            db.commit()
        worktree_id = _target(db, tenant_id, account)
        auth_id = _grant(db, tenant_id, session_id, account)
    finally:
        db.close()

    contents = {
        "src/a.py": "def auth(user):\n    old()\n    return 1\n",
        "src/b.py": "def b(user):\n    old()\n    return 1\n",
    }

    def fake_device_call(tenant_id, device_id, execution_context, tool, arguments):
        if tool == "local_read_file":
            return {"content": contents[arguments["path"]]}
        if tool == "local_apply_patch":
            if arguments["path"] == "src/b.py":
                raise RuntimeError("device: disk full")
            return {"backup": ".bak"}
        return {}

    with patch.object(delivery_apply, "_device_call", side_effect=fake_device_call):
        with TestClient(app) as client:
            response = client.post(
                f"/api/change-reviews/sessions/{session_id}/delivery-apply/plan",
                headers=_headers(account),
                json={"worktreeId": worktree_id},
            )
            assert response.status_code == 200, response.text
            plan = response.json()
            response = client.post(
                f"/api/change-reviews/sessions/{session_id}/delivery-apply",
                headers=_headers(account),
                json={
                    "authorizationId": auth_id,
                    "worktreeId": worktree_id,
                    "planHash": plan["planHash"],
                },
            )
            assert response.status_code == 409, response.text
            detail = response.json()["detail"]
            assert "Apply 未完全成功" in detail["message"]
            apply_row = detail["latest"]["apply"]
            assert apply_row["status"] == "partial"
            assert apply_row["appliedCount"] == 1
            assert apply_row["failedCount"] == 1


def test_execute_rejects_reject_authorization():
    account = new_tenant("Apply Reject")
    tenant_id = account["user"]["tenant_id"]
    db = tenant_db(tenant_id)
    try:
        data = _clean_scenario(db, tenant_id)
        worktree_id = _target(db, tenant_id, account)
        # 先 APPROVE，再 REJECT
        auth_id = _grant(db, tenant_id, data["session_id"], account)
        with TestClient(app) as client:
            gate = client.get(
                f"/api/change-reviews/sessions/{data['session_id']}/delivery-gate",
                headers=_headers(account),
            ).json()
            client.post(
                f"/api/change-reviews/sessions/{data['session_id']}/delivery-gate/authorizations",
                headers=_headers(account),
                json={
                    "action": "REJECT",
                    "reason": "重新评估后决定不交付",
                    "expectedFingerprint": gate["fingerprint"],
                },
            )
    finally:
        db.close()
    with TestClient(app) as client:
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply/plan",
            headers=_headers(account),
            json={"worktreeId": worktree_id},
        )
        assert response.status_code == 200, response.text
        plan = response.json()
        response = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-apply",
            headers=_headers(account),
            json={
                "authorizationId": auth_id,
                "worktreeId": worktree_id,
                "planHash": plan["planHash"],
            },
        )
        assert response.status_code == 409, response.text
        assert "已被更新的记录替换" in response.json()["detail"]["message"]

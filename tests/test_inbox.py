"""「需要你」收件箱：三类来源聚合、计数与租户隔离。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _seed(account: dict) -> dict[str, str]:
    from services.api import database

    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    approval_execution = str(uuid.uuid4())
    approval_id = str(uuid.uuid4())
    question_run = str(uuid.uuid4())
    failed_run = str(uuid.uuid4())
    tool_id = str(uuid.uuid4())

    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,"
            "transport,risk_level,enabled) VALUES(?,?,'crm_delete','1.0.0','d',?,'builtin','HIGH',TRUE)",
            (tool_id, tenant_id, '{"type":"object","properties":{}}'),
        )
        for run_id, status in (
            (question_run, "waiting_approval"),
            (failed_run, "failed"),
            (approval_execution, "running"),
        ):
            db.execute(
                "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id,created_by) "
                "VALUES(?,?,?,?,?,?)",
                (run_id, tenant_id, "agent", status, run_id, user_id),
            )
        db.execute(
            "INSERT INTO tool_executions(id,tenant_id,tool_id,requested_by,tool_name,status,arguments_json) "
            "VALUES(?,?,?,?,'crm_delete','waiting_approval','{}')",
            (approval_execution, tenant_id, tool_id, user_id),
        )
        db.execute(
            "INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,status,expires_at) "
            "VALUES(?,?,?,?,'pending',?)",
            (approval_id, tenant_id, approval_execution, user_id, datetime.now(UTC) + timedelta(hours=1)),
        )
        db.commit()
    finally:
        db.close()
    return {
        "approval_id": approval_id,
        "approval_run": approval_execution,
        "question_run": question_run,
        "failed_run": failed_run,
    }


def test_inbox_aggregates_approvals_questions_and_failures():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Inbox Tenant")
    seeded = _seed(account)
    with TestClient(app) as client:
        response = client.get("/api/inbox", headers=_headers(account))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["counts"] == {"approval": 1, "question": 1, "failure": 1, "total": 3}
        kinds = [item["kind"] for item in body["items"]]
        assert kinds == ["approval", "question", "failure"]

        approval = body["items"][0]
        assert approval["approval_id"] == seeded["approval_id"]
        assert approval["run_id"] is None, "the seeded execution has no parent run"
        assert approval["severity"] == "high"
        assert approval["requested_by"] == account["user"]["id"]

        question = body["items"][1]
        assert question["run_id"] == seeded["question_run"]
        assert question["status"] == "waiting_approval"

        failure = body["items"][2]
        assert failure["run_id"] == seeded["failed_run"]
        assert failure["severity"] == "high"

        only_failures = client.get("/api/inbox?kinds=failure", headers=_headers(account)).json()
        assert only_failures["counts"]["total"] == 3, "counts describe every bucket, filters only narrow items"
        assert [item["kind"] for item in only_failures["items"]] == ["failure"]


def test_inbox_is_tenant_scoped_and_admin_wide():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api.main import app

    owner = register_account("Inbox Owner Tenant")
    _seed(owner)
    stranger = register_account("Inbox Stranger Tenant")
    with TestClient(app) as client:
        assert client.get("/api/inbox", headers=_headers(stranger)).json()["counts"]["total"] == 0

        # 同租户的普通成员看不到别人的审批与失败，但管理员能看到全租户。
        import uuid

        from services.api import database

        tenant_id = owner["user"]["tenant_id"]
        peer_id = str(uuid.uuid4())
        db = database.connect(tenant_id)
        try:
            db.execute(
                "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
                "VALUES(?,?,'peer-inbox@example.test','Peer','h')",
                (peer_id, tenant_id),
            )
            db.commit()
        finally:
            db.close()
        peer = {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}
        assert client.get("/api/inbox", headers=peer).json()["counts"]["total"] == 0
        assert client.get("/api/inbox", headers=_headers(owner)).json()["counts"]["total"] == 3

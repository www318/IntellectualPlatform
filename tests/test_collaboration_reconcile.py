"""UNCERTAIN 执行的安全对账：只接受已核实的子运行结论。"""
from __future__ import annotations

import uuid

from conftest import register_account


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _seed_uncertain(account: dict, *, child_status: str = "completed",
                    answer: str = "child answer", error: str = "",
                    child_tenant: str | None = None) -> dict:
    from services.api import collaboration_executions as queue, collaboration_store, database
    from services.team import AgentProfile, CollaborationRun, TaskGraph, TaskSpec

    tenant = account["user"]["tenant_id"]
    agent_id = str(uuid.uuid4())
    child_id = str(uuid.uuid4())
    db = database.connect(tenant)
    try:
        db.execute(
            "INSERT INTO agent_definitions(id,tenant_id,name,status) VALUES(?,?,?,'active')",
            (agent_id, tenant, "Reconcile Agent"),
        )
        run = CollaborationRun(
            objective="对账验证",
            graph=TaskGraph([TaskSpec("a", "对账任务")]),
            tenant_id=tenant,
        )
        run.assign([AgentProfile(agent_id, "Reconcile Agent", frozenset())])
        collaboration_store.create_run(db, run)
        run.start("a")
        collaboration_store.save_run(db, run, expected_version=0)
        execution_id = queue.enqueue(db, tenant, run.run_id, "a", 1,
                                     requested_by=account["user"]["id"])
        claimed = queue.claim_next(db, tenant, owner="test-worker", lease_seconds=60)
        assert claimed is not None and claimed["id"] == execution_id
        queue.mark_running(db, execution_id, owner="test-worker",
                           generation=claimed["lease_generation"], child_run_id=child_id)
        db.execute(
            "UPDATE collaboration_task_executions SET status='UNCERTAIN',error='worker lost' "
            "WHERE id=?",
            (execution_id,),
        )
        db.commit()
    finally:
        db.close()

    target = child_tenant or tenant
    db = database.connect(target)
    try:
        child_agent_id = agent_id
        if target != tenant:
            # V099 起 agent_runs 复合外键要求 (tenant_id, agent_id) 必须落在
            # 本租户 agent_definitions 里——跨租户 agent 绑定已无法写入。
            # 被测攻击面是「执行记录的 child_run_id 指向他租户的 run」，所以
            # 子 run 以目标租户自己的 agent 合法落库，保持指针跨租户即可。
            child_agent_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO agent_definitions(id,tenant_id,name,status) VALUES(?,?,?,'active')",
                (child_agent_id, target, "Foreign Reconcile Agent"),
            )
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,question,status,answer,error) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (child_id, target, None, child_agent_id, "question", child_status, answer, error),
        )
        db.commit()
    finally:
        db.close()

    return {"run_id": run.run_id, "execution_id": execution_id, "child_id": child_id}


def _reconcile(client, account: dict, seeded: dict, action: str,
               expected_version: int, note: str = "") -> tuple[int, dict]:
    response = client.post(
        f"/api/collaborations/{seeded['run_id']}/tasks/a/executions/"
        f"{seeded['execution_id']}/reconcile",
        headers=_headers(account),
        json={"action": action, "expected_version": expected_version, "note": note},
    )
    return response.status_code, response.json()


def _execution(payload: dict, execution_id: str) -> dict:
    return next(item for item in payload["executions"] if item["id"] == execution_id)


def test_reconcile_completed_child_marks_task_success():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Reconcile Success Tenant")
    seeded = _seed_uncertain(account)
    with TestClient(app) as client:
        status, payload = _reconcile(client, account, seeded, "recheck", 0)
        assert status == 200
        assert payload["reconciliation"]["recommendation"] == "completed"
        version = _execution(payload, seeded["execution_id"])["reconcile_version"]

        status, payload = _reconcile(client, account, seeded, "accept", version)
        assert status == 200, payload
        execution = _execution(payload, seeded["execution_id"])
        assert execution["status"] == "SUCCEEDED"
        assert execution["result"]["answer"] == "child answer"
        assert payload["tasks"]["a"]["status"] == "SUCCEEDED"
        assert payload["status"] == "REVIEWING"
        assert len(payload["executions"]) == 1  # 没有创建第二个子运行


def test_reconcile_failed_child_keeps_failure():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Reconcile Failure Tenant")
    seeded = _seed_uncertain(account, child_status="failed", error="tool crashed")
    with TestClient(app) as client:
        status, payload = _reconcile(client, account, seeded, "recheck", 0)
        assert status == 200
        assert payload["reconciliation"]["recommendation"] == "failed"
        version = _execution(payload, seeded["execution_id"])["reconcile_version"]

        status, payload = _reconcile(client, account, seeded, "mark_failed", version)
        assert status == 200, payload
        assert _execution(payload, seeded["execution_id"])["status"] == "FAILED"
        assert payload["tasks"]["a"]["status"] == "FAILED"
        assert payload["status"] == "FAILED"
        assert "tool crashed" in (payload["tasks"]["a"]["error"] or "")


def test_reconcile_running_child_cannot_be_accepted():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Reconcile Running Tenant")
    seeded = _seed_uncertain(account, child_status="running")
    with TestClient(app) as client:
        status, payload = _reconcile(client, account, seeded, "recheck", 0)
        assert status == 200
        assert payload["reconciliation"]["recommendation"] == "running"
        version = _execution(payload, seeded["execution_id"])["reconcile_version"]

        status, _ = _reconcile(client, account, seeded, "accept", version)
        assert status == 409

        # 旧版本提交同样被拒绝。
        status, _ = _reconcile(client, account, seeded, "defer", 0, note="稍后重查")
        assert status == 409


def test_reconcile_missing_child_stays_uncertain():
    from fastapi.testclient import TestClient

    from services.api import database

    from services.api.main import app

    account = register_account("Reconcile Missing Tenant")
    seeded = _seed_uncertain(account)
    tenant = account["user"]["tenant_id"]
    db = database.connect(tenant)
    try:
        db.execute("UPDATE collaboration_task_executions SET child_run_id=NULL WHERE id=?",
                   (seeded["execution_id"],))
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        status, payload = _reconcile(client, account, seeded, "recheck", 0)
        assert status == 200
        assert payload["reconciliation"]["recommendation"] == "missing"
        version = _execution(payload, seeded["execution_id"])["reconcile_version"]
        status, _ = _reconcile(client, account, seeded, "accept", version)
        assert status == 409


def test_reconcile_duplicate_submission_is_rejected():
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Reconcile Duplicate Tenant")
    seeded = _seed_uncertain(account)
    with TestClient(app) as client:
        status, payload = _reconcile(client, account, seeded, "recheck", 0)
        assert status == 200
        version = _execution(payload, seeded["execution_id"])["reconcile_version"]

        first, _ = _reconcile(client, account, seeded, "accept", version)
        second, _ = _reconcile(client, account, seeded, "accept", version)
        assert first == 200
        assert second == 409


def test_reconcile_rejects_child_from_another_tenant():
    from fastapi.testclient import TestClient

    from services.api.main import app

    owner = register_account("Reconcile Owner Tenant")
    other = register_account("Reconcile Other Tenant")
    seeded = _seed_uncertain(owner, child_tenant=other["user"]["tenant_id"])
    with TestClient(app) as client:
        status, payload = _reconcile(client, owner, seeded, "recheck", 0)
        assert status == 200
        assert payload["reconciliation"]["recommendation"] == "missing"
        version = _execution(payload, seeded["execution_id"])["reconcile_version"]
        status, _ = _reconcile(client, owner, seeded, "accept", version)
        assert status == 409
        detail = client.get(f"/api/collaborations/{seeded['run_id']}", headers=_headers(owner)).json()
        assert detail["tasks"]["a"]["status"] == "RUNNING"


def test_reconcile_requires_tenant_admin():
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app
    from conftest import issue_token

    admin = register_account("Reconcile Admin Gate Tenant")
    seeded = _seed_uncertain(admin)
    tenant_id = admin["user"]["tenant_id"]
    member_id, role_id = str(uuid.uuid4()), str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (member_id, tenant_id, f"member-{member_id[:8]}@example.test", "Tenant Member", "not-a-real-hash"),
        )
        db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,?)", (role_id, tenant_id, "member"))
        db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, member_id, role_id))
        db.commit()
    finally:
        db.close()
    member = {"access_token": issue_token(member_id, tenant_id)}

    with TestClient(app) as client:
        status, payload = _reconcile(client, member, seeded, "recheck", 0)
        assert status == 403
        assert payload["detail"] == "Tenant administrator role required"

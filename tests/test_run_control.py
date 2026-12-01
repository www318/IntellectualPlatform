"""运行控制：取消、重试与执行器的协作式取消。"""
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

from services.api.database import connect


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _seed_run(
    account: dict,
    status: str = "running",
    *,
    with_question: bool = False,
    with_approval: bool = False,
) -> dict[str, str]:
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    run_id = str(uuid.uuid4())
    question_id = str(uuid.uuid4())
    db = connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,question,status,answer) "
            "VALUES(?,?,?,'整理季度报告',?,'')",
            (run_id, tenant_id, user_id, status),
        )
        db.execute(
            "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id,created_by,completed_at) "
            "VALUES(?,?,'agent',?,?,?,?)",
            (run_id, tenant_id, status, run_id, user_id,
             datetime.now(UTC) if status in {"failed", "cancelled", "succeeded"} else None),
        )
        if with_question:
            db.execute(
                "INSERT INTO agent_run_questions(id,tenant_id,run_id,step_id,question,status) "
                "VALUES(?,?,?,'step1','使用哪一年的数据？','pending')",
                (question_id, tenant_id, run_id),
            )
        if with_approval:
            tool = db.execute(
                "SELECT id FROM tool_definitions WHERE tenant_id=? AND name='ask_user' LIMIT 1",
                (tenant_id,),
            ).fetchone()
            execution_id, approval_id = str(uuid.uuid4()), str(uuid.uuid4())
            db.execute(
                "INSERT INTO tool_executions(id,tenant_id,run_id,tool_id,requested_by,tool_name,status,arguments_json) "
                "VALUES(?,?,?,?,?,?,'waiting_approval','{}')",
                (execution_id, tenant_id, run_id, tool["id"] if tool else None, user_id, "ask_user"),
            )
            db.execute(
                "INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,approver_user_id,status,expires_at) "
                "VALUES(?,?,?,?,?,'pending',now() + interval '10 minutes')",
                (approval_id, tenant_id, execution_id, user_id, user_id),
            )
        db.commit()
    finally:
        db.close()
    return {"run_id": run_id, "question_id": question_id}


def test_cancel_stops_the_run_and_clears_pending_work():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Run Cancel Tenant")
    seeded = _seed_run(account, "waiting_input", with_question=True, with_approval=True)
    with TestClient(app) as client:
        response = client.post(
            f"/api/agent/runs/{seeded['run_id']}/cancel", headers=_headers(account),
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "cancelled"

        again = client.post(
            f"/api/agent/runs/{seeded['run_id']}/cancel", headers=_headers(account),
        )
        assert again.status_code == 409

    db = connect(account["user"]["tenant_id"])
    try:
        run = db.execute(
            "SELECT status,answer FROM agent_runs WHERE id=?", (seeded["run_id"],),
        ).fetchone()
        execution = db.execute(
            "SELECT status,completed_at FROM execution_runs WHERE id=?", (seeded["run_id"],),
        ).fetchone()
        question = db.execute(
            "SELECT status FROM agent_run_questions WHERE id=?", (seeded["question_id"],),
        ).fetchone()
        approval = db.execute(
            "SELECT status,reason FROM tool_approvals WHERE tenant_id=? AND status='expired' "
            "ORDER BY created_at DESC LIMIT 1",
            (account["user"]["tenant_id"],),
        ).fetchone()
    finally:
        db.close()
    assert run["status"] == "cancelled"
    assert run["answer"] == ""
    assert execution["status"] == "cancelled"
    assert execution["completed_at"] is not None
    assert question["status"] == "cancelled"
    assert approval is not None and approval["reason"] == "Run cancelled"


def test_cancel_rejects_other_tenants_and_unfinished_runs():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    owner = register_account("Run Cancel Owner")
    stranger = register_account("Run Cancel Stranger")
    seeded = _seed_run(owner, "running")
    finished = _seed_run(owner, "failed")
    with TestClient(app) as client:
        hidden = client.post(
            f"/api/agent/runs/{seeded['run_id']}/cancel", headers=_headers(stranger),
        )
        assert hidden.status_code == 404

        completed = client.post(
            f"/api/agent/runs/{finished['run_id']}/cancel", headers=_headers(owner),
        )
        assert completed.status_code == 409


def test_retry_refuses_uncertain_and_non_terminal_runs():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Run Retry Guard")
    running = _seed_run(account, "running")
    uncertain = _seed_run(account, "failed")
    db = connect(account["user"]["tenant_id"])
    try:
        db.execute(
            "INSERT INTO agent_tool_executions(id,tenant_id,run_id,idempotency_key,tool_call_id,"
            "tool_name,arguments_sha256,status) VALUES(?,?,?,?,?,?,?,'UNCERTAIN')",
            (
                str(uuid.uuid4()), account["user"]["tenant_id"], uncertain["run_id"],
                uuid.uuid4().hex * 2, "call-1", "knowledge_search", "0" * 64,
            ),
        )
        db.commit()
    finally:
        db.close()
    with TestClient(app) as client:
        active = client.post(
            f"/api/agent/runs/{running['run_id']}/retry", headers=_headers(account),
        )
        assert active.status_code == 409

        blocked = client.post(
            f"/api/agent/runs/{uncertain['run_id']}/retry", headers=_headers(account),
        )
        assert blocked.status_code == 409
        assert "不确定" in blocked.text


def test_retry_restarts_a_failed_run_and_reopens_its_question(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app
    from services.api.routers import agent as agent_router

    async def noop(tenant_id: str, user_id: str, run_id: str) -> None:
        return None

    monkeypatch.setattr(agent_router, "resume_run_in_background", noop)
    account = register_account("Run Retry Tenant")
    seeded = _seed_run(account, "failed", with_question=True)
    db = connect(account["user"]["tenant_id"])
    try:
        db.execute(
            "UPDATE agent_run_questions SET status='cancelled' WHERE id=?",
            (seeded["question_id"],),
        )
        db.commit()
    finally:
        db.close()
    with TestClient(app) as client:
        response = client.post(
            f"/api/agent/runs/{seeded['run_id']}/retry", headers=_headers(account),
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "running"

    db = connect(account["user"]["tenant_id"])
    try:
        run = db.execute("SELECT status,error FROM agent_runs WHERE id=?", (seeded["run_id"],)).fetchone()
        question = db.execute(
            "SELECT status,answer FROM agent_run_questions WHERE id=?", (seeded["question_id"],),
        ).fetchone()
        execution = db.execute(
            "SELECT status,completed_at FROM execution_runs WHERE id=?", (seeded["run_id"],),
        ).fetchone()
    finally:
        db.close()
    assert run["status"] == "running"
    assert question["status"] == "pending"
    assert question["answer"] == ""
    assert execution["status"] == "running"
    assert execution["completed_at"] is None


def test_execute_plan_cancels_between_levels():
    from services.agent_runtime.orchestrator import Plan, PlanStep, execute_plan

    called: list[str] = []
    flag = {"cancel": False}

    async def executor(step, arguments):
        called.append(step.step_id)
        flag["cancel"] = True
        return {"ok": True}

    plan = Plan(
        steps=[
            PlanStep(step_id="step1", tool="knowledge_search"),
            PlanStep(step_id="step2", tool="knowledge_search", depends_on=["step1"]),
        ],
        question="整理报告",
    )
    outcomes = asyncio.run(
        execute_plan(plan, executor, should_cancel=lambda: flag["cancel"]),
    )
    assert called == ["step1"]
    assert outcomes[0].status == "completed"
    assert outcomes[1].status == "skipped"
    assert outcomes[1].error == "run cancelled"

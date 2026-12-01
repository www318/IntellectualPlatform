"""Agent 主动提问：暂停事件、规划器排除、回答接口与收件箱。"""
from __future__ import annotations

import asyncio
import uuid

from services.api.database import connect


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _seed(
    account: dict,
    *,
    run_status: str = "waiting_input",
    question_status: str = "pending",
) -> dict[str, str]:
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    run_id = str(uuid.uuid4())
    question_id = str(uuid.uuid4())
    db = connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,question,status,answer) "
            "VALUES(?,?,?,'请帮我整理季度报告',?,'')",
            (run_id, tenant_id, user_id, run_status),
        )
        db.execute(
            "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id,created_by) "
            "VALUES(?,?,'agent',?,?,?)",
            (run_id, tenant_id, run_status, run_id, user_id),
        )
        db.execute(
            "INSERT INTO agent_run_questions(id,tenant_id,run_id,step_id,question,options_json,status,answer) "
            "VALUES(?,?,?,'step1','使用哪一年的数据？',?,?,?)",
            (question_id, tenant_id, run_id, '["2024","2025"]', question_status,
             "2025" if question_status == "answered" else ""),
        )
        db.commit()
    finally:
        db.close()
    return {"run_id": run_id, "question_id": question_id}


def test_map_event_exposes_waiting_input_and_questions():
    from services.api.execution_events import map_event

    done = map_event(
        {"type": "done", "status": "waiting_input", "question_id": "q-1"}, "run-1", 3,
    )
    assert done is not None
    event_type, status, index_status, payload = done
    assert event_type == "execution.run.waiting_input"
    assert status == "waiting_input"
    assert index_status == "waiting_input"
    assert payload["question_id"] == "q-1"

    asked = map_event(
        {
            "type": "question", "question_id": "q-1", "step_id": "step1",
            "question": "使用哪一年的数据？", "options": ["2024", "2025"],
        },
        "run-1", 4,
    )
    assert asked is not None
    assert asked[0] == "execution.question.asked"
    assert asked[3]["options"] == ["2024", "2025"]

    answered = map_event(
        {"type": "question_answered", "question_id": "q-1", "answer_chars": 4}, "run-1", 5,
    )
    assert answered is not None
    assert answered[0] == "execution.question.answered"
    assert answered[3]["answer_chars"] == 4


def test_deterministic_plan_never_falls_back_to_ask_user():
    from services.agent_runtime.planner import deterministic_plan

    search = {
        "name": "knowledge_search",
        "description": "Search authorized documents in the knowledge base",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        "enabled": True,
    }
    ask = {
        "name": "ask_user",
        "description": "Ask the user a clarifying question",
        "input_schema": {
            "type": "object",
            "properties": {"question": {"type": "string"}},
            "required": ["question"],
        },
        "enabled": True,
    }
    normal = deterministic_plan("请总结一下这份文档", [search, ask])
    assert [step["tool"] for step in normal] == ["knowledge_search"]

    # ask_user is a deliberate LLM decision, never a lexical fallback: with no
    # other tool available the plan stays empty and the caller answers directly.
    assert deterministic_plan("请总结一下这份文档", [ask]) == []


def test_execute_plan_reports_a_question_pause():
    from services.agent_runtime.orchestrator import (
        Plan,
        PlanStep,
        TransientToolError,
        execute_plan,
    )

    async def executor(step, arguments):
        raise TransientToolError("使用哪一年的数据？", "question_required", question_id="q-1")

    plan = Plan(steps=[PlanStep(step_id="step1", tool="ask_user")], question="整理报告")
    outcomes = asyncio.run(execute_plan(plan, executor))
    assert outcomes[0].status == "waiting_input"
    assert outcomes[0].question_id == "q-1"


def test_run_detail_and_inbox_surface_the_pending_question():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Question Inbox Tenant")
    seeded = _seed(account)
    with TestClient(app) as client:
        run = client.get(f"/api/runs/{seeded['run_id']}", headers=_headers(account))
        assert run.status_code == 200, run.text
        body = run.json()
        assert body["status"] == "waiting_input"
        assert body["pending_question"]["id"] == seeded["question_id"]
        assert body["pending_question"]["options"] == ["2024", "2025"]

        inbox = client.get("/api/inbox?kinds=question", headers=_headers(account))
        assert inbox.status_code == 200, inbox.text
        items = inbox.json()["items"]
        assert [item["run_id"] for item in items] == [seeded["run_id"]]
        assert items[0]["title"] == "使用哪一年的数据？"
        assert items[0]["subtitle"] == "Agent 提问 · 等待你的回答"


def test_answer_moves_question_to_answered_and_is_idempotent():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Question Answer Tenant")
    seeded = _seed(account)
    with TestClient(app) as client:
        response = client.post(
            f"/api/agent/questions/{seeded['question_id']}/answer",
            json={"answer": "使用 2025 年数据"},
            headers=_headers(account),
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "answered"

        db = connect(account["user"]["tenant_id"])
        try:
            row = db.execute(
                "SELECT status,answer,answered_by FROM agent_run_questions WHERE id=?",
                (seeded["question_id"],),
            ).fetchone()
        finally:
            db.close()
        assert row["status"] == "answered"
        assert row["answer"] == "使用 2025 年数据"
        assert str(row["answered_by"]) == account["user"]["id"]

        again = client.post(
            f"/api/agent/questions/{seeded['question_id']}/answer",
            json={"answer": "重复回答"},
            headers=_headers(account),
        )
        assert again.status_code == 409


def test_answer_rejects_a_stranger_and_a_run_that_is_not_waiting():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api.main import app

    owner = register_account("Question Owner Tenant")
    seeded = _seed(owner)
    stranger = register_account("Question Stranger Tenant")
    with TestClient(app) as client:
        denied = client.post(
            f"/api/agent/questions/{seeded['question_id']}/answer",
            json={"answer": "越权回答"},
            headers=_headers(stranger),
        )
        assert denied.status_code == 404, "another tenant must not see the question"

        not_waiting = _seed(owner, run_status="running")
        rejected = client.post(
            f"/api/agent/questions/{not_waiting['question_id']}/answer",
            json={"answer": "数据"},
            headers=_headers(owner),
        )
        assert rejected.status_code == 409

        peer_id = str(uuid.uuid4())
        db = connect(owner["user"]["tenant_id"])
        try:
            db.execute(
                "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
                "VALUES(?,?,'peer-question@example.test','Peer','h')",
                (peer_id, owner["user"]["tenant_id"]),
            )
            db.commit()
        finally:
            db.close()
        peer = {"Authorization": f"Bearer {issue_token(peer_id, owner['user']['tenant_id'])}"}
        forbidden = client.post(
            f"/api/agent/questions/{seeded['question_id']}/answer",
            json={"answer": "同租户但非所有者"},
            headers=peer,
        )
        assert forbidden.status_code == 403

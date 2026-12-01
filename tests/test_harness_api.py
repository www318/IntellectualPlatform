"""Generic Harness API, Agent plugins and ask_user resume.

The new ``/api/harness`` door is a facade over the existing Agent run and
execution endpoints, so these tests pin down two things at once: the new
surface works, and the old behaviour (external Harness events, ask_user
pause/resume) did not regress when the Agent/Runtime logic moved into plugins.
"""
from __future__ import annotations

import json
import sys
import textwrap
import uuid


def _account(email: str) -> dict:
    from conftest import register_account

    return register_account(
        tenant_name="Harness API Tenant", name="Harness API User", email=email,
    )


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _kb(client, headers) -> str:
    response = client.post(
        "/api/knowledge-bases", headers=headers, json={"name": "Harness KB", "description": ""},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _tools(client, headers) -> dict[str, str]:
    return {row["name"]: row["tool_id"] for row in client.get("/api/tools", headers=headers).json()}


def _agent(client, headers, tool_ids: list[str], name: str = "Harness Agent") -> str:
    response = client.post(
        "/api/agents", headers=headers, json={"name": name, "tool_ids": tool_ids},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _harness(client, headers, *, name: str, config: dict, kind: str = "external") -> dict:
    response = client.post(
        "/api/harnesses",
        headers=headers,
        json={
            "name": name, "kind": kind, "version": "1",
            "capabilities": ["tools"], "config": config,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _events(client, headers, run_id: str) -> list[dict]:
    response = client.get(
        f"/api/harness/runs/{run_id}/events?format=json", headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["events"]


def _event_types(events: list[dict]) -> list[str]:
    return [event["event_type"] for event in events]


def _seed_waiting_run(account: dict) -> dict[str, str]:
    from services.api.database import connect

    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    run_id = str(uuid.uuid4())
    question_id = str(uuid.uuid4())
    db = connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,question,status,answer) "
            "VALUES(?,?,?,'请帮我整理季度报告','waiting_input','')",
            (run_id, tenant_id, user_id),
        )
        db.execute(
            "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id,created_by) "
            "VALUES(?,?,'agent','waiting_input',?,?)",
            (run_id, tenant_id, run_id, user_id),
        )
        db.execute(
            "INSERT INTO agent_run_questions(id,tenant_id,run_id,step_id,question,options_json,status) "
            "VALUES(?,?,?,'step1','使用哪一年的数据？','[\"2024\",\"2025\"]','pending')",
            (question_id, tenant_id, run_id),
        )
        db.commit()
    finally:
        db.close()
    return {"run_id": run_id, "question_id": question_id}


def test_harness_api_creates_reads_and_emits_events_for_a_native_run():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("harness-native@example.test")
        headers = _headers(account)
        kb_id = _kb(client, headers)

        response = client.post(
            "/api/harness/runs",
            headers=headers,
            json={"knowledge_base_id": kb_id, "question": "How does deployment work?"},
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "completed"
        run_id = body["run_id"]

        detail = client.get(f"/api/harness/runs/{run_id}", headers=headers)
        assert detail.status_code == 200, detail.text
        run = detail.json()
        assert run["id"] == run_id
        assert run["status"] == "succeeded"
        assert run["answer"] == body["answer"]
        assert run["question"] == "How does deployment work?"

        events = _events(client, headers, run_id)
        types = _event_types(events)
        assert "execution.plan.created" in types
        assert "execution.answer.ready" in types
        assert types[-1] == "execution.run.succeeded"
        sequences = [event["aggregate_version"] for event in events]
        assert sequences == list(range(1, len(events) + 1))


def test_harness_api_lists_builtin_plugins_and_capabilities():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("harness-plugins@example.test")
        response = client.get("/api/harness/plugins", headers=_headers(account))
        assert response.status_code == 200, response.text

        plugins = {item["key"]: item for item in response.json()["plugins"]}
        for key in ("ipx.agent.native", "ipx.agent.external", "ipx.rag.knowledge"):
            assert key in plugins, plugins
            assert plugins[key]["trust"] == "builtin"
            assert plugins[key]["capabilities"], key
        assert {"type": "agent", "id": "external-runtime"} in plugins["ipx.agent.external"]["capabilities"]


def test_harness_api_cancel_is_authorized_and_closes_the_question():
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    owner = _account("harness-cancel-owner@example.test")
    seeded = _seed_waiting_run(owner)
    stranger = _account("harness-cancel-stranger@example.test")

    with TestClient(app) as client:
        denied = client.get(f"/api/harness/runs/{seeded['run_id']}", headers=_headers(stranger))
        assert denied.status_code == 404

        cancelled = client.post(
            f"/api/harness/runs/{seeded['run_id']}/cancel", headers=_headers(owner),
        )
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"

        detail = client.get(f"/api/harness/runs/{seeded['run_id']}", headers=_headers(owner))
        assert detail.status_code == 200, detail.text
        assert detail.json()["status"] == "cancelled"
        assert detail.json()["pending_question"] is None

        events = _events(client, _headers(owner), seeded["run_id"])
        assert events[-1]["event_type"] == "execution.run.cancelled"

    db = connect(owner["user"]["tenant_id"])
    try:
        row = db.execute(
            "SELECT status FROM agent_run_questions WHERE id=?", (seeded["question_id"],),
        ).fetchone()
        assert row["status"] == "cancelled"
    finally:
        db.close()


def test_external_harness_runs_through_the_harness_api(tmp_path):
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    script = tmp_path / "harness_api_fake.py"
    script.write_text(textwrap.dedent("""
        import json, sys

        request = json.loads(sys.stdin.readline())
        assert request["type"] == "run"
        assert request["question"] == "external through the new door"

        def emit(payload):
            print(json.dumps(payload), flush=True)

        emit({"type": "tool_call", "call_id": "c1", "tool": "read_file",
              "arguments": {"path": "notes.txt"}})
        emit({"type": "tool_result", "call_id": "c1", "status": "completed",
              "result": {"bytes": 5}})
        emit({"type": "usage", "model": "fake-model",
              "prompt_tokens": 13, "completion_tokens": 9})
        emit({"type": "final", "answer": "external answer", "citations": []})
    """), encoding="utf-8")

    with TestClient(app) as client:
        account = _account("harness-external@example.test")
        headers = _headers(account)
        harness = _harness(
            client, headers, name="Fake External",
            config={"command": [sys.executable, str(script)], "protocol": "ipx-jsonl",
                    "timeout_seconds": 10},
        )
        agent_id = _agent(client, headers, [], name="External Harness Agent")
        patched = client.patch(
            f"/api/agents/{agent_id}", headers=headers, json={"harness_id": harness["id"]},
        )
        assert patched.status_code == 200, patched.text
        kb_id = _kb(client, headers)

        response = client.post(
            "/api/harness/runs",
            headers=headers,
            json={
                "knowledge_base_id": kb_id,
                "agent_id": agent_id,
                "question": "external through the new door",
            },
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["answer"] == "external answer"
        assert body["mode"] == "external-harness"
        assert body["steps"][0]["tool"] == "read_file"

        types = _event_types(_events(client, headers, body["run_id"]))
        for expected in (
            "execution.harness.started",
            "execution.tool.started",
            "execution.tool.succeeded",
            "execution.usage.reported",
            "execution.answer.ready",
        ):
            assert expected in types, types
        assert types[-1] == "execution.run.succeeded"

        db = connect(account["user"]["tenant_id"])
        try:
            step = db.execute(
                "SELECT tool_name,status FROM agent_run_steps WHERE run_id=? ORDER BY step_index",
                (body["run_id"],),
            ).fetchone()
            assert step["tool_name"] == "read_file"
            assert step["status"] == "completed"
            usage = db.execute(
                "SELECT prompt_tokens,completion_tokens FROM model_usage WHERE run_id=?",
                (body["run_id"],),
            ).fetchone()
            assert usage["prompt_tokens"] == 13
            assert usage["completion_tokens"] == 9
        finally:
            db.close()


def test_ask_user_answer_resumes_and_continues_with_the_next_step(monkeypatch):
    """追问 → 回答 → 继续：回答是 step1 的结果，不是最终答案。

    The planner is forced to ask, then write a file. After the answer, the
    stored plan replays: ``ask_user`` returns the recorded answer and the write
    step still runs, so the final answer is the write result instead of the
    text the user typed.
    """
    from fastapi.testclient import TestClient
    from services.agent_runtime import harness as harness_module
    from services.api.database import connect
    from services.api.main import app

    def fake_planner(question: str, schemas):
        assert question == "生成年度报告"
        return [
            {
                "step_id": "step1",
                "tool": "ask_user",
                "arguments": {"question": "请选择年份", "options": ["2024", "2025"]},
            },
            {
                "step_id": "step2",
                "tool": "workspace_write",
                "arguments": {"path": "report.txt", "content": "2025 报告"},
                "depends_on": ["step1"],
            },
        ]

    monkeypatch.setattr(harness_module, "planner_for", lambda *args, **kwargs: fake_planner)

    with TestClient(app) as client:
        account = _account("harness-ask-user@example.test")
        headers = _headers(account)
        tools = _tools(client, headers)
        agent_id = _agent(
            client, headers, [tools["ask_user"], tools["workspace_write"]],
            name="Ask User Agent",
        )
        kb_id = _kb(client, headers)

        first = client.post(
            "/api/harness/runs",
            headers=headers,
            json={"knowledge_base_id": kb_id, "agent_id": agent_id, "question": "生成年度报告"},
        )
        assert first.status_code == 201, first.text
        paused = first.json()
        assert paused["status"] == "waiting_input"
        assert paused["question"] == "请选择年份"
        assert paused["question_options"] == ["2024", "2025"]
        assert paused["question_id"]

        answered = client.post(
            f"/api/agent/questions/{paused['question_id']}/answer",
            headers=headers,
            json={"answer": "2025 年"},
        )
        assert answered.status_code == 200, answered.text

        run = client.get(f"/api/harness/runs/{paused['run_id']}", headers=headers)
        assert run.status_code == 200, run.text
        detail = run.json()
        assert detail["status"] == "succeeded"
        assert "report.txt" in detail["answer"]
        assert detail["answer"] != "2025 年", "the answer must not echo the user's reply"

        types = _event_types(_events(client, headers, paused["run_id"]))
        assert "execution.question.asked" in types
        assert "execution.question.answered" in types
        assert types[-1] == "execution.run.succeeded"

    db = connect(account["user"]["tenant_id"])
    try:
        row = db.execute(
            "SELECT status FROM agent_runs WHERE id=?", (paused["run_id"],),
        ).fetchone()
        assert row["status"] == "completed"
        question = db.execute(
            "SELECT status,answer FROM agent_run_questions WHERE id=?", (paused["question_id"],),
        ).fetchone()
        assert question["status"] == "answered"
        assert question["answer"] == "2025 年"
    finally:
        db.close()


def test_native_plugin_normalizes_ask_user_only_and_mirrored_plans():
    from services.agent_runtime.orchestrator import Plan, PlanStep
    from services.harness_plugins.agent_native import normalize_plan

    only_question = Plan(
        steps=[PlanStep(step_id="s1", tool="ask_user", arguments={"question": "请补充信息"})],
        question="帮我处理",
    )
    assert normalize_plan(only_question, "帮我处理").steps == []

    mixed = Plan(
        steps=[
            PlanStep(step_id="s1", tool="ask_user", arguments={"question": "帮我处理"}),
            PlanStep(step_id="s2", tool="workspace_write", arguments={"path": "a.txt", "content": "x"}),
        ],
        question="帮我处理",
    )
    normalized = normalize_plan(mixed, "帮我处理")
    assert [step.tool for step in normalized.steps] == ["workspace_write"]

"""统一任务控制面：身份、过滤、事件游标与真实能力矩阵。"""
from __future__ import annotations

import uuid

from services.api import database


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _kb(db, tenant_id: str, user_id: str) -> str:
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Task Control KB',?)",
        (kb_id, tenant_id, user_id),
    )
    db.commit()
    return kb_id


def _agent_id(db, tenant_id: str) -> str:
    return db.execute(
        "SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'",
        (tenant_id,),
    ).fetchone()["id"]


def _insert_run(db, tenant_id: str, user_id: str, *, run_id: str | None = None,
                status: str = "running", kind: str = "agent",
                parent_run_id: str | None = None, schedule_id: str | None = None,
                question: str = "测试任务", answer: str = "", error: str = "") -> str:
    run_id = run_id or str(uuid.uuid4())
    if kind == "agent":
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,"
            "question,status,answer,error) VALUES(?,?,?,?,?,?,?,?,?)",
            (run_id, tenant_id, user_id, _agent_id(db, tenant_id), None,
             question, status, answer, error),
        )
    db.execute(
        "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id,parent_run_id,"
        "schedule_id,created_by,next_sequence,permission_mode) "
        "VALUES(?,?,?,?,?,?,?,?,0,'default')",
        (run_id, tenant_id, kind, status, run_id, parent_run_id, schedule_id, user_id),
    )
    db.commit()
    return run_id


def _insert_event(db, tenant_id: str, run_id: str, sequence: int, event_type: str) -> None:
    db.execute(
        "INSERT INTO run_events(id,tenant_id,run_id,sequence,event_type,payload) "
        "VALUES(?,?,?,?,?,'{}')",
        (str(uuid.uuid4()), tenant_id, run_id, sequence, event_type),
    )
    db.commit()


def test_task_visibility_and_owner_filter():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Task Control Tenant")
    other = register_account("Task Control Other")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        mine = _insert_run(db, tenant_id, user_id, question="my run")
        _insert_run(db, other["user"]["tenant_id"], other["user"]["id"], question="other run")
    finally:
        db.close()

    with TestClient(app) as client:
        listed = client.get("/api/task-control/tasks", headers=_headers(account))
        assert listed.status_code == 200, listed.text
        assert [item["id"] for item in listed.json()] == [mine]
        assert "answer" not in listed.json()[0]
        assert client.get(f"/api/task-control/tasks/{mine}", headers=_headers(other)).status_code == 404
        others = client.get("/api/task-control/tasks", headers=_headers(other)).json()
        assert [item["id"] for item in others] and mine not in [item["id"] for item in others]


def test_device_filter_and_event_cursor():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Task Control Device")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    device_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        with_device = _insert_run(db, tenant_id, user_id, question="device run")
        _insert_run(db, tenant_id, user_id, question="server run")
        db.execute(
            "INSERT INTO devices(id,tenant_id,name,created_by) VALUES(?,?,'Mac',?)",
            (device_id, tenant_id, user_id),
        )
        db.execute(
            "INSERT INTO device_requests(id,tenant_id,device_id,tool_name,status,arguments_json,run_id) "
            "VALUES(?,?,?,'local_read_file','ok','{}',?)",
            (str(uuid.uuid4()), tenant_id, device_id, with_device),
        )
        _insert_event(db, tenant_id, with_device, 1, "execution.run.started")
        _insert_event(db, tenant_id, with_device, 2, "execution.step.finished")
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        filtered = client.get(
            "/api/task-control/tasks", headers=_headers(account), params={"device_id": device_id},
        )
        assert filtered.status_code == 200, filtered.text
        assert [item["id"] for item in filtered.json()] == [with_device]

        first = client.get(
            f"/api/task-control/tasks/{with_device}/events",
            headers=_headers(account), params={"after": 0, "limit": 1},
        ).json()
        assert [event["aggregate_version"] for event in first["events"]] == [1]
        assert first["next_after"] == 1
        second = client.get(
            f"/api/task-control/tasks/{with_device}/events",
            headers=_headers(account), params={"after": first["next_after"]},
        ).json()
        assert [event["aggregate_version"] for event in second["events"]] == [2]


def test_pause_is_explicitly_unsupported():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Task Control Pause")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        run_id = _insert_run(db, tenant_id, user_id)
    finally:
        db.close()

    with TestClient(app) as client:
        response = client.post(f"/api/task-control/tasks/{run_id}/pause", headers=_headers(account))
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail["code"] == "unsupported_action"
        assert detail["action"] == "pause"
        assert detail["supported"] is False
        snapshot = client.get(f"/api/task-control/tasks/{run_id}", headers=_headers(account)).json()
        assert snapshot["status"] == "running"
        assert snapshot["actions"]["pause"]["supported"] is False


def test_cancel_is_idempotent(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app
    from services.api.routers import agent as agent_routes

    account = register_account("Task Control Cancel")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        run_id = _insert_run(db, tenant_id, user_id)
    finally:
        db.close()

    with TestClient(app) as client:
        first = client.post(f"/api/task-control/tasks/{run_id}/cancel", headers=_headers(account))
        assert first.status_code == 200, first.text
        assert first.json()["status"] == "cancelled"
        assert first.json()["unchanged"] is False
        second = client.post(f"/api/task-control/tasks/{run_id}/cancel", headers=_headers(account))
        assert second.status_code == 200
        assert second.json()["unchanged"] is True


def test_resume_claims_waiting_approval_once(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app
    from services.api.routers import agent as agent_routes

    calls: list[tuple] = []
    monkeypatch.setattr(agent_routes, "resume_run_in_background", lambda *args, **kwargs: calls.append(args))

    account = register_account("Task Control Resume")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        run_id = _insert_run(db, tenant_id, user_id, status="waiting_approval")
    finally:
        db.close()

    with TestClient(app) as client:
        first = client.post(f"/api/task-control/tasks/{run_id}/resume", headers=_headers(account))
        assert first.status_code == 202, first.text
        assert first.json()["accepted"] is True
        second = client.post(f"/api/task-control/tasks/{run_id}/resume", headers=_headers(account))
        assert second.status_code == 200
        assert second.json()["already_resuming"] is True
    assert calls, "resume must hand the run back to the background runner"


def test_input_answers_waiting_question(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app
    from services.api.routers import agent as agent_routes

    monkeypatch.setattr(agent_routes, "resume_run_in_background", lambda *args, **kwargs: None)

    account = register_account("Task Control Input")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        run_id = _insert_run(db, tenant_id, user_id, status="waiting_input")
        question_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_run_questions(id,tenant_id,run_id,question,status) "
            "VALUES(?,?,?,'选哪个？','pending')",
            (question_id, tenant_id, run_id),
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        answered = client.post(
            f"/api/task-control/tasks/{run_id}/input",
            headers=_headers(account), json={"answer": "选 A"},
        )
        assert answered.status_code == 200, answered.text
        assert answered.json()["question_id"] == question_id
        again = client.post(
            f"/api/task-control/tasks/{run_id}/input",
            headers=_headers(account), json={"answer": "选 B"},
        )
        assert again.status_code == 409


def test_wait_returns_terminal_and_timeout():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Task Control Wait")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        done = _insert_run(db, tenant_id, user_id, status="succeeded")
        running = _insert_run(db, tenant_id, user_id, status="running")
    finally:
        db.close()

    with TestClient(app) as client:
        terminal = client.post(
            f"/api/task-control/tasks/{done}/wait",
            headers=_headers(account), json={"timeout_seconds": 1},
        ).json()
        assert terminal["terminal"] is True
        assert terminal["timed_out"] is False
        timed_out = client.post(
            f"/api/task-control/tasks/{running}/wait",
            headers=_headers(account), json={"timeout_seconds": 1},
        ).json()
        assert timed_out["terminal"] is False
        assert timed_out["timed_out"] is True


def test_preview_has_no_side_effects():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Task Control Preview")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        kb_id = _kb(db, tenant_id, user_id)
        before = db.execute("SELECT count(*) AS n FROM execution_runs").fetchone()["n"]
    finally:
        db.close()

    with TestClient(app) as client:
        preview = client.post(
            "/api/task-control/preview",
            headers=_headers(account),
            json={"question": "预览一次运行", "knowledge_base_id": kb_id},
        )
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert body["agent"]["name"] == "Knowledge Assistant"
        assert body["harness"]["kind"]
        assert body["actions"]["pause"]["supported"] is False
        assert body["warnings"]
        missing = client.post(
            "/api/task-control/preview",
            headers=_headers(account),
            json={"question": "预览", "agent_id": str(uuid.uuid4())},
        )
        assert missing.status_code == 404

    db = database.connect(tenant_id)
    try:
        after = db.execute("SELECT count(*) AS n FROM execution_runs").fetchone()["n"]
    finally:
        db.close()
    assert after == before


def test_non_agent_kinds_are_read_only():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Task Control Workflow")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        run_id = _insert_run(db, tenant_id, user_id, kind="workflow", status="running")
    finally:
        db.close()

    with TestClient(app) as client:
        snapshot = client.get(f"/api/task-control/tasks/{run_id}", headers=_headers(account))
        assert snapshot.status_code == 200, snapshot.text
        assert snapshot.json()["kind"] == "workflow"
        assert snapshot.json()["actions"]["cancel"]["supported"] is False
        for action in ("pause", "resume", "cancel"):
            response = client.post(
                f"/api/task-control/tasks/{run_id}/{action}", headers=_headers(account),
            )
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == "unsupported_action"

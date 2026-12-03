"""Autonomy v1: schedule CRUD, due claiming and worker dispatch."""
from __future__ import annotations

import uuid

from services.api import database
from services.autonomy import worker as autonomy_worker


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _kb(db, tenant_id: str, user_id: str) -> str:
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (kb_id, tenant_id, user_id),
    )
    db.commit()
    return kb_id


def test_schedule_crud_and_tenant_isolation():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Autonomy Tenant")
    other = register_account("Autonomy Other")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        kb_id = _kb(db, tenant_id, user_id)
    finally:
        db.close()

    with TestClient(app) as client:
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        created = client.post(
            "/api/autonomy/schedules",
            headers=_headers(account),
            json={
                "name": "每日政策摘要", "agent_id": agent_id, "knowledge_base_id": kb_id,
                "question": "贴息政策有哪些？", "interval_seconds": 300,
            },
        )
        assert created.status_code == 201, created.text
        schedule = created.json()
        assert schedule["interval_seconds"] == 300
        assert schedule["enabled"] is True
        assert schedule["allowed_tools"] == []
        assert schedule["max_risk_level"] == "MEDIUM"
        assert schedule["agent_name"]
        assert schedule["knowledge_base_name"] == "KB"

        high_risk = client.post(
            "/api/autonomy/schedules",
            headers=_headers(account),
            json={
                "name": "high-risk", "agent_id": agent_id, "knowledge_base_id": kb_id,
                "question": "test", "interval_seconds": 300,
                "allowed_tools": ["does-not-exist"], "max_risk_level": "MEDIUM",
            },
        )
        assert high_risk.status_code == 422

        listed = client.get("/api/autonomy/schedules", headers=_headers(account))
        assert [item["id"] for item in listed.json()] == [schedule["id"]]
        assert client.get("/api/autonomy/schedules", headers=_headers(other)).json() == []

        paused = client.patch(
            f"/api/autonomy/schedules/{schedule['id']}",
            headers=_headers(account),
            json={"enabled": False, "interval_seconds": 600},
        )
        assert paused.status_code == 200
        assert paused.json()["enabled"] is False
        assert paused.json()["interval_seconds"] == 600

        invalid = client.post(
            "/api/autonomy/schedules",
            headers=_headers(account),
            json={
                "name": "bad", "agent_id": str(uuid.uuid4()), "knowledge_base_id": kb_id,
                "question": "test", "interval_seconds": 300,
            },
        )
        assert invalid.status_code == 422

        deleted = client.delete(f"/api/autonomy/schedules/{schedule['id']}", headers=_headers(account))
        assert deleted.status_code == 204


def test_claim_advances_next_run_and_worker_dispatches():
    from conftest import register_account

    account = register_account("Autonomy Worker Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        kb_id = _kb(db, tenant_id, user_id)
        agent_id = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'", (tenant_id,)
        ).fetchone()["id"]
        schedule_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_schedules(id,tenant_id,user_id,agent_id,knowledge_base_id,name,question,"
            "interval_seconds,enabled,next_run_at) VALUES(?,?,?,?,?,'due','问题',300,TRUE,now() - interval '1 second')",
            (schedule_id, tenant_id, user_id, agent_id, kb_id),
        )
        db.commit()

        claimed = autonomy_worker.claim_due(db, 5)
        assert [item["id"] for item in claimed] == [schedule_id]
        assert autonomy_worker.claim_due(db, 5) == []

        # Make it due again and dispatch with a fake poster.
        db.execute("UPDATE agent_schedules SET next_run_at=now() - interval '1 second' WHERE id=?", (schedule_id,))
        db.commit()
        calls = []
        run_id = str(uuid.uuid4())

        def poster(url, token, payload):
            calls.append((url, token, payload))
            return {"run_id": run_id, "status": "queued"}

        original_token = autonomy_worker.identity.service_token
        autonomy_worker.identity.service_token = lambda tenant, user: ("token-1", 60)
        try:
            results = autonomy_worker.run_once(5, db=db, poster=poster)
        finally:
            autonomy_worker.identity.service_token = original_token
        assert results == [{"run_id": run_id, "status": "queued"}]
        assert calls[0][1] == "token-1"
        assert calls[0][2]["agent_id"] == str(agent_id)
        assert calls[0][2]["schedule_id"] == schedule_id
        row = db.execute(
            "SELECT last_run_id,last_error FROM agent_schedules WHERE id=?", (schedule_id,)
        ).fetchone()
        assert str(row["last_run_id"]) == run_id
        assert row["last_error"] == ""
    finally:
        db.close()


def test_tool_policy_caps_risk_and_allowlist():
    from services.agent_runtime.tool_policy import filter_tools

    tools = [
        {"name": "knowledge_search", "risk_level": "LOW"},
        {"name": "crm", "risk_level": "HIGH"},
    ]
    assert [tool["name"] for tool in filter_tools(tools, [], "MEDIUM")] == ["knowledge_search"]
    assert filter_tools(tools, ["crm"], "MEDIUM") == []
    assert [tool["name"] for tool in filter_tools(tools, ["crm"], "HIGH")] == ["crm"]


def test_run_now_uses_agent_run_path(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app
    from services.api.routers import autonomy as autonomy_router

    account = register_account("Autonomy Run Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        kb_id = _kb(db, tenant_id, user_id)
    finally:
        db.close()

    run_id = str(uuid.uuid4())

    async def fake_run(body, auth, db):
        return {"run_id": run_id, "status": "queued", "question": body.question}

    monkeypatch.setattr(autonomy_router, "create_agent_run", fake_run)
    with TestClient(app) as client:
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        schedule = client.post(
            "/api/autonomy/schedules",
            headers=_headers(account),
            json={
                "name": "立即运行", "agent_id": agent_id, "knowledge_base_id": kb_id,
                "question": "现在执行", "interval_seconds": 300,
            },
        ).json()
        result = client.post(f"/api/autonomy/schedules/{schedule['id']}/run", headers=_headers(account))
        assert result.status_code == 200
        assert result.json()["run_id"] == run_id
        refreshed = client.get(f"/api/autonomy/schedules/{schedule['id']}", headers=_headers(account)).json()
        assert refreshed["last_run_id"] == run_id


def test_schedule_run_history_is_tenant_scoped():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Autonomy History Tenant")
    other = register_account("Autonomy History Other")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        kb_id = _kb(db, tenant_id, user_id)
        agent_id = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'",
            (tenant_id,),
        ).fetchone()["id"]
        schedule_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_schedules(id,tenant_id,user_id,agent_id,knowledge_base_id,name,"
            "question,interval_seconds,enabled,next_run_at) "
            "VALUES(?,?,?,?,?,'history','问题',300,TRUE,now() + interval '5 minutes')",
            (schedule_id, tenant_id, user_id, agent_id, kb_id),
        )
        run_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
        for index, run_id in enumerate(run_ids):
            db.execute(
                "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,"
                "question,status,answer,error,schedule_id) VALUES(?,?,?,?,?,'问题',?,?,'',?)",
                (run_id, tenant_id, user_id, agent_id, kb_id,
                 "completed" if index == 0 else "failed", "ok", schedule_id),
            )
            db.execute(
                "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id,schedule_id,"
                "created_by,next_sequence,permission_mode) "
                "VALUES(?,?,'agent',?,?,?,?,0,'default')",
                (run_id, tenant_id, "succeeded" if index == 0 else "failed", run_id,
                 schedule_id, user_id),
            )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        history = client.get(
            f"/api/autonomy/schedules/{schedule_id}/runs", headers=_headers(account),
        )
        assert history.status_code == 200, history.text
        assert {item["id"] for item in history.json()} == set(run_ids)
        assert client.get(
            f"/api/autonomy/schedules/{schedule_id}/runs", headers=_headers(other),
        ).status_code == 404

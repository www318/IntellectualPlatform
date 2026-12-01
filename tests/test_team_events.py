"""Agent Team 看板与 Replay：团队事件写入统一 run_events，看板读出任务状态。"""
from __future__ import annotations


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_team_run_emits_board_events_and_serves_the_board(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    monkeypatch.setenv("IPX_PLANNER_MODE", "off")
    account = register_account("Team Board Tenant")
    with TestClient(app) as client:
        kb = client.post("/api/knowledge-bases", headers=_headers(account), json={"name": "团队看板库"})
        assert kb.status_code == 201, kb.text
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        team = client.post("/api/teams", headers=_headers(account), json={
            "name": "看板团队", "member_ids": [agent_id], "max_tasks": 2,
        }).json()

        started = client.post(f"/api/teams/{team['id']}/runs", headers=_headers(account), json={
            "knowledge_base_id": kb.json()["id"], "objective": "总结制度要点",
        })
        assert started.status_code == 201, started.text
        run = started.json()
        run_id = run["id"]

        board_response = client.get(f"/api/team-runs/{run_id}/board", headers=_headers(account))
        assert board_response.status_code == 200, board_response.text
        board = board_response.json()
        assert board["run"]["id"] == run_id
        assert board["stats"]["total"] == len(run["tasks"])
        assert board["stats"]["succeeded"] == len(run["tasks"])
        assert board["columns"]["succeeded"] == [task["task_key"] for task in run["tasks"]]
        task = board["tasks"][0]
        assert task["column"] == "succeeded"
        assert task["child_run_id"]
        assert task["agent_name"]

        events = client.get(
            f"/api/runs/{run_id}/events?format=json&limit=200", headers=_headers(account)
        )
        assert events.status_code == 200, events.text
        body = events.json()
        assert body["terminal"] is True
        assert body["status"] == "succeeded"
        types = [event["event_type"] for event in body["events"]]
        assert types[0] == "execution.team.started"
        assert "execution.team.task.started" in types
        assert "execution.team.task.succeeded" in types
        assert types[-1] == "execution.team.succeeded"
        assert all(event["payload"]["run_kind"] == "team" for event in body["events"])
        task_event = next(event for event in body["events"] if event["event_type"] == "execution.team.task.succeeded")
        assert task_event["payload"]["task_key"] == task["task_key"]


def test_team_board_is_limited_to_the_creator_or_admins(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api import database
    from services.api.main import app

    monkeypatch.setenv("IPX_PLANNER_MODE", "off")
    account = register_account("Team Board Owner")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        import uuid

        peer_id = str(uuid.uuid4())
        db = database.connect(tenant_id)
        try:
            db.execute(
                "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
                "VALUES(?,?,'peer-board@example.test','Peer','h')",
                (peer_id, tenant_id),
            )
            db.commit()
        finally:
            db.close()

        kb = client.post("/api/knowledge-bases", headers=_headers(account), json={"name": "隔离库"}).json()
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        team = client.post("/api/teams", headers=_headers(account), json={
            "name": "隔离团队", "member_ids": [agent_id],
        }).json()
        started = client.post(f"/api/teams/{team['id']}/runs", headers=_headers(account), json={
            "knowledge_base_id": kb["id"], "objective": "权限检查",
        }).json()
        run_id = started["id"]

        peer = {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}
        assert client.get(f"/api/team-runs/{run_id}/board", headers=peer).status_code == 403

        stranger = register_account("Team Board Stranger")
        assert client.get(f"/api/team-runs/{run_id}/board", headers=_headers(stranger)).status_code == 404

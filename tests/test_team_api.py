"""多 Agent 团队：配置权限、成员校验与一次真实团队运行。"""
from __future__ import annotations

from services.api import database


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _create_kb(client, account) -> str:
    created = client.post("/api/knowledge-bases", headers=_headers(account), json={"name": "团队知识库"})
    assert created.status_code == 201
    return created.json()["id"]


def test_team_configuration_is_admin_only_and_tenant_scoped():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api.main import app

    account = register_account("Team Config Tenant")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        agents = client.get("/api/agents", headers=_headers(account)).json()
        assert len(agents) >= 1
        member_ids = [agent["id"] for agent in agents]

        created = client.post("/api/teams", headers=_headers(account), json={
            "name": "研发小组", "description": "改代码与评审", "member_ids": member_ids,
            "supervisor_agent_id": member_ids[0], "max_tasks": 5,
        })
        assert created.status_code == 201, created.text
        team = created.json()
        assert team["max_tasks"] == 5
        assert {member["agent_id"] for member in team["members"]} == set(member_ids)

        listed = client.get("/api/teams", headers=_headers(account))
        assert listed.status_code == 200
        assert listed.json()[0]["name"] == "研发小组"

        duplicate = client.post("/api/teams", headers=_headers(account), json={
            "name": "研发小组", "member_ids": member_ids,
        })
        assert duplicate.status_code == 409

        unknown_member = client.post("/api/teams", headers=_headers(account), json={
            "name": "幽灵小组", "member_ids": ["00000000-0000-0000-0000-000000000000"],
        })
        assert unknown_member.status_code == 422

        # 普通成员能看团队，但不能改配置。
        import uuid
        peer_id = str(uuid.uuid4())
        db = database.connect(tenant_id)
        try:
            db.execute(
                "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'peer-team@example.test','Peer','h')",
                (peer_id, tenant_id),
            )
            db.commit()
        finally:
            db.close()
        peer_headers = {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}
        assert client.get("/api/teams", headers=peer_headers).status_code == 200
        assert client.post("/api/teams", headers=peer_headers, json={
            "name": "越权小组", "member_ids": member_ids,
        }).status_code == 403

        # 其他租户既看不到团队，也不能用别人的团队发起运行。
        other = register_account("Team Other Tenant")
        assert client.get("/api/teams", headers=_headers(other)).json() == []
        foreign_run = client.post(f"/api/teams/{team['id']}/runs", headers=_headers(other), json={
            "knowledge_base_id": _create_kb(client, other), "objective": "越权运行",
        })
        assert foreign_run.status_code == 404

        assert client.delete(f"/api/teams/{team['id']}", headers=_headers(account)).status_code == 204


def test_team_run_executes_tasks_in_restricted_child_runs(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    # 固定走确定性分解，避免测试依赖外部模型。
    monkeypatch.setenv("IPX_PLANNER_MODE", "off")
    account = register_account("Team Run Tenant")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        kb_id = _create_kb(client, account)
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        team = client.post("/api/teams", headers=_headers(account), json={
            "name": "单人团队", "member_ids": [agent_id], "max_tasks": 2,
        }).json()

        started = client.post(f"/api/teams/{team['id']}/runs", headers=_headers(account), json={
            "knowledge_base_id": kb_id, "objective": "总结团队知识库里的制度要点",
        })
        assert started.status_code == 201, started.text
        run = started.json()
        assert run["status"] in {"completed", "partial"}, run
        assert len(run["tasks"]) == 1
        task = run["tasks"][0]
        assert task["status"] == "SUCCEEDED", task
        assert task["child_run_id"]
        assert run["final_answer"]

        db = database.connect(tenant_id)
        try:
            child = db.execute(
                "SELECT sandbox_profile,delegation_depth,parent_run_id FROM agent_runs WHERE id=?",
                (task["child_run_id"],),
            ).fetchone()
            supervisor = db.execute(
                "SELECT sandbox_profile FROM agent_runs WHERE id=?", (run["supervisor_run_id"],)
            ).fetchone()
        finally:
            db.close()
        assert child["sandbox_profile"] == "restricted"
        assert int(child["delegation_depth"]) == 1
        assert str(child["parent_run_id"]) == str(run["supervisor_run_id"])
        assert supervisor["sandbox_profile"] == "restricted"

        detail = client.get(f"/api/team-runs/{run['id']}", headers=_headers(account))
        assert detail.status_code == 200
        assert detail.json()["tasks"][0]["task_key"] == "t1"

        recent = client.get("/api/team-runs", headers=_headers(account))
        assert recent.status_code == 200
        assert recent.json()[0]["task_count"] == 1

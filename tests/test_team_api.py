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
        assert any(t["id"] == team["id"] and t["name"] == "研发小组" for t in listed.json())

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
        other_teams = client.get("/api/teams", headers=_headers(other)).json()
        assert all(t["id"] != team["id"] for t in other_teams)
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

        preview = client.post(f"/api/teams/{team['id']}/plan", headers=_headers(account), json={
            "objective": "总结团队知识库里的制度要点", "max_tasks": 2,
        })
        assert preview.status_code == 200, preview.text
        planned_tasks = preview.json()["tasks"]
        assert planned_tasks[0]["agent_id"] == agent_id
        assert planned_tasks[0]["depends_on"] == []
        import uuid
        run_id = str(uuid.uuid4())

        started = client.post(f"/api/teams/{team['id']}/runs", headers=_headers(account), json={
            "knowledge_base_id": kb_id, "objective": "总结团队知识库里的制度要点",
            "planned_tasks": planned_tasks, "run_id": run_id,
        })
        assert started.status_code == 201, started.text
        run = started.json()
        assert run["status"] in {"completed", "partial"}, run
        assert len(run["tasks"]) == 1
        task = run["tasks"][0]
        assert task["status"] == "SUCCEEDED", task
        assert task["child_run_id"]
        assert run["final_answer"]
        assert client.post(f"/api/team-runs/{run['id']}/cancel", headers=_headers(account)).status_code == 409

        retry = client.post(f"/api/teams/{team['id']}/runs", headers=_headers(account), json={
            "knowledge_base_id": kb_id, "objective": "总结团队知识库里的制度要点",
            "planned_tasks": planned_tasks, "run_id": run_id,
        })
        assert retry.status_code == 201, retry.text
        assert retry.json()["id"] == run_id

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
        board = client.get(f"/api/team-runs/{run['id']}/board", headers=_headers(account))
        assert board.status_code == 200, board.text
        supervisor_id = board.json()["run"]["supervisor_run_id"]
        assert supervisor_id == run["supervisor_run_id"]
        assert board.json()["run"]["project_id"] == run["project_id"]
        tree = client.get(f"/api/runs/{supervisor_id}/tree", headers=_headers(account))
        assert tree.status_code == 200, tree.text
        assert any(node["run_id"] == task["child_run_id"] for node in tree.json()["runs"])
        assert board.json()["run"]["total_tokens"] >= 0
        assert board.json()["tasks"][0]["worktree"] is None

        recent = client.get("/api/team-runs", headers=_headers(account))
        assert recent.status_code == 200
        assert recent.json()[0]["task_count"] == 1

        # 指挥中心按 supervisor run 精确反查；过滤必须只命中关联的 Team Run。
        filtered = client.get(
            f"/api/team-runs?supervisor_run_id={run['supervisor_run_id']}", headers=_headers(account)
        )
        assert filtered.status_code == 200
        assert [row["id"] for row in filtered.json()] == [run["id"]]
        missing = client.get(
            "/api/team-runs?supervisor_run_id=00000000-0000-0000-0000-000000000000",
            headers=_headers(account),
        )
        assert missing.status_code == 200
        assert missing.json() == []


def test_team_cancel_signals_running_children_and_marks_pending_tasks_cancelled():
    from fastapi.testclient import TestClient
    import uuid

    from conftest import register_account
    from services.api.execution_events import ensure_execution_run
    from services.api.main import app

    account = register_account("Team Cancel Tenant")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        kb_id = _create_kb(client, account)
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        team_id = client.post("/api/teams", headers=_headers(account), json={
            "name": "取消验证团队", "member_ids": [agent_id],
        }).json()["id"]
        run_id, supervisor_id, child_id = (str(uuid.uuid4()) for _ in range(3))
        db = database.connect(tenant_id)
        try:
            version = db.execute(
                "SELECT id FROM agent_versions WHERE tenant_id=? AND agent_id=? ORDER BY version DESC LIMIT 1",
                (tenant_id, agent_id),
            ).fetchone()
            if version is None:
                version = db.execute(
                    "INSERT INTO agent_versions(tenant_id,agent_id,version,name) VALUES(?,?,1,'取消路径测试') RETURNING id",
                    (tenant_id, agent_id),
                ).fetchone()
            version_id = version["id"]
            db.execute(
                "INSERT INTO agent_team_runs(id,tenant_id,team_id,knowledge_base_id,objective,status,"
                "supervisor_run_id,created_by) VALUES(?,?,?,?,?,'RUNNING',?,?)",
                (run_id, tenant_id, team_id, kb_id, "测试取消", supervisor_id, account["user"]["id"]),
            )
            db.execute(
                "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,question,status,"
                "sandbox_profile,parent_run_id) VALUES(?,?,?,?,?,?,'running','restricted',NULL)",
                (supervisor_id, tenant_id, account["user"]["id"], agent_id, kb_id, "测试取消"),
            )
            db.execute(
                "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,question,status,"
                "sandbox_profile,parent_run_id,agent_version_id) VALUES(?,?,?,?,?,?,'running','restricted',?,?)",
                (child_id, tenant_id, account["user"]["id"], agent_id, kb_id, "运行中的子任务", supervisor_id, version_id),
            )
            ensure_execution_run(db, tenant_id, run_id, created_by=account["user"]["id"], kind="team")
            ensure_execution_run(db, tenant_id, child_id, created_by=account["user"]["id"])
            db.execute(
                "INSERT INTO agent_team_tasks(id,tenant_id,team_run_id,task_key,title,instruction,agent_id,"
                "depends_on,status,child_run_id) VALUES(?,?,?,?,?,?,?,?::jsonb,'RUNNING',?)",
                (str(uuid.uuid4()), tenant_id, run_id, "t1", "子任务", "正在执行", agent_id, "[]", child_id),
            )
            db.execute(
                "INSERT INTO agent_team_tasks(id,tenant_id,team_run_id,task_key,title,instruction,agent_id,"
                "depends_on,status) VALUES(?,?,?,?,?,?,?,?::jsonb,'PENDING')",
                (str(uuid.uuid4()), tenant_id, run_id, "t2", "等待任务", "尚未开始", agent_id, "[]"),
            )
            db.commit()
        finally:
            db.close()

        cancelled = client.post(f"/api/team-runs/{run_id}/cancel", headers=_headers(account))
        assert cancelled.status_code == 200, cancelled.text
        db = database.connect(tenant_id)
        try:
            assert db.execute("SELECT status FROM agent_runs WHERE id=?", (child_id,)).fetchone()["status"] == "cancelled"
            assert db.execute("SELECT status FROM execution_runs WHERE id=?", (child_id,)).fetchone()["status"] == "cancelled"
            assert db.execute("SELECT status FROM agent_team_runs WHERE id=?", (run_id,)).fetchone()["status"] == "cancelled"
            statuses = {row["status"] for row in db.execute("SELECT status FROM agent_team_tasks WHERE team_run_id=?", (run_id,)).fetchall()}
            assert statuses == {"CANCELLED"}
        finally:
            db.close()


def test_failed_coder_blocks_dependent_regression(monkeypatch):
    from fastapi.testclient import TestClient
    from conftest import register_account
    from services.api.main import app
    from services.api.routers import agent

    calls = []

    async def failed(kb, query, *args, **kwargs):
        calls.append(query.question)
        return {"status": "failed", "error": "write failed"}

    monkeypatch.setattr(agent, "execute_agent_run", failed)
    account = register_account("Failed Coder")
    with TestClient(app) as client:
        headers = _headers(account)
        kb = _create_kb(client, account)
        member = client.get("/api/agents", headers=headers).json()[0]["id"]
        team = client.post("/api/teams", headers=headers, json={
            "name": "修复失败测试", "member_ids": [member],
        }).json()
        response = client.post(f"/api/teams/{team['id']}/runs", headers=headers, json={
            "knowledge_base_id": kb, "objective": "修复后回归",
            "planned_tasks": [
                {"task_key": "fix", "instruction": "fix code", "agent": member},
                {"task_key": "regression", "instruction": "test code", "agent": member,
                 "depends_on": ["fix"]},
            ],
        })
        assert response.status_code == 201, response.text
        assert calls == ["fix code"]
        assert response.json()["status"] == "failed"
        assert {t["task_key"]: t["status"] for t in response.json()["tasks"]} == {
            "fix": "FAILED", "regression": "CANCELLED",
        }

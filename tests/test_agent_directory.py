"""Digital-employee directory: capability summary, counts and tenant isolation."""
from __future__ import annotations

import uuid

from services.api import database


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_directory_summarises_capabilities_per_tenant():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api.main import app

    account = register_account("Directory Tenant")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]

    with TestClient(app) as client:
        created = client.post(
            "/api/agents",
            headers=_headers(account),
            json={"name": "合同审阅助手", "description": "审阅采购合同", "max_steps": 5},
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]
        assert created.json()["tools"], "创建 Agent 时应默认绑定 knowledge_search"

        db = database.connect(tenant_id)
        try:
            db.execute(
                "INSERT INTO skill_definitions(id,tenant_id,name,description,content,enabled,scope,agent_id,status) "
                "VALUES(?,?,?,'合同审阅要点','重点看付款与违约条款',TRUE,'agent',?,'published')",
                (str(uuid.uuid4()), tenant_id, f"合同审阅-{uuid.uuid4().hex[:6]}", agent_id),
            )
            db.execute(
                "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,question,status) "
                "VALUES(?,?,?,?,NULL,'看看这份合同','completed')",
                (str(uuid.uuid4()), tenant_id, user_id, agent_id),
            )
            db.commit()
        finally:
            db.close()

        directory = client.get("/api/agents/directory", headers=_headers(account))
        assert directory.status_code == 200
        entry = next(item for item in directory.json() if item["id"] == agent_id)
        assert entry["tool_count"] == 1
        assert entry["tool_count"] == len(entry["tools"])
        assert "knowledge_search" in entry["tools"]
        assert entry["skill_count"] == 1
        assert entry["run_count"] == 1
        assert entry["last_run_status"] == "completed"
        assert entry["last_run_at"]

        # 普通成员也能看到目录：它是使用入口，不是配置入口。
        peer_id = str(uuid.uuid4())
        db = database.connect(tenant_id)
        try:
            db.execute(
                "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'peer-directory@example.test','Peer','h')",
                (peer_id, tenant_id),
            )
            db.commit()
        finally:
            db.close()
        peer_headers = {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}
        assert client.get("/api/agents/directory", headers=peer_headers).status_code == 200

        # 另一个租户看不到这位数字员工（每个租户另有种子 Agent，不算泄露）。
        other = register_account("Other Directory Tenant")
        other_directory = client.get("/api/agents/directory", headers=_headers(other))
        assert other_directory.status_code == 200
        assert all(item["id"] != agent_id for item in other_directory.json())
        assert all(item["name"] != "合同审阅助手" for item in other_directory.json())

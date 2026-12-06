"""Skill Engine v1: scoped visibility, append-only versions and import/export."""
from __future__ import annotations

import uuid

from services.agent_runtime import skills as skill_service
from services.api import database


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _create(client, account: dict, **overrides):
    body = {
        "name": "policy-answer",
        "description": "当问题涉及贴息、置换、个贷时使用",
        "content": "# 政策回答\n\n先给结论。",
        "scope": "enterprise",
        "status": "published",
        **overrides,
    }
    return client.post("/api/skills", headers=_headers(account), json=body)


def test_update_and_rollback_append_versions():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Version Tenant")
    with TestClient(app) as client:
        created = _create(client, account)
        assert created.status_code == 201
        skill_id = created.json()["id"]
        assert created.json()["version"] == 1

        updated = client.patch(
            f"/api/skills/{skill_id}",
            headers=_headers(account),
            json={"content": "# 政策回答\n\n先给结论，再列依据。", "change_note": "add evidence"},
        )
        assert updated.status_code == 200
        assert updated.json()["version"] == 2

        versions = client.get(f"/api/skills/{skill_id}/versions", headers=_headers(account)).json()
        assert [item["version"] for item in versions] == [2, 1]

        rolled = client.post(
            f"/api/skills/{skill_id}/rollback",
            headers=_headers(account),
            json={"version": 1, "change_note": "restore v1"},
        )
        assert rolled.status_code == 200
        assert rolled.json()["version"] == 3
        assert "再列依据" not in rolled.json()["content"]

        versions = client.get(f"/api/skills/{skill_id}/versions", headers=_headers(account)).json()
        assert [item["version"] for item in versions] == [3, 2, 1]
        assert versions[0]["change_note"] == "restore v1"


def test_visibility_is_scope_aware_and_tenant_scoped():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api.main import app

    first = register_account("Scope Tenant")
    second = register_account("Other Tenant")
    tenant_id = first["user"]["tenant_id"]
    admin_id = first["user"]["id"]

    db = database.connect(tenant_id)
    org_id, department_id, peer_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    try:
        db.execute("INSERT INTO organizations(id,tenant_id,name) VALUES(?,?,'研发中心')", (org_id, tenant_id))
        db.execute(
            "INSERT INTO departments(id,tenant_id,organization_id,name) VALUES(?,?,?,'平台组')",
            (department_id, tenant_id, org_id),
        )
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'peer@example.test','Peer','h')",
            (peer_id, tenant_id),
        )
        db.execute(
            "INSERT INTO department_members(tenant_id,department_id,user_id) VALUES(?,?,?)",
            (tenant_id, department_id, admin_id),
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        enterprise = _create(client, first, name="enterprise-skill")
        personal = _create(client, first, name="personal-skill", scope="personal")
        agent = _create(client, first, name="agent-skill", scope="agent", agent_id=None)
        assert enterprise.status_code == 201
        assert personal.status_code == 201
        assert agent.status_code == 422, "agent scope requires an agent"

        agents = client.get("/api/agents", headers=_headers(first)).json()
        agent_scope = _create(client, first, name="agent-skill", scope="agent", agent_id=agents[0]["id"])
        department = _create(
            client, first, name="department-skill", scope="department", department_id=department_id,
        )
        assert agent_scope.status_code == 201
        assert department.status_code == 201

    db = database.connect(tenant_id)
    try:
        admin_skills = skill_service.load_skills(db, tenant_id, admin_id, agents[0]["id"])
        peer_skills = skill_service.load_skills(db, tenant_id, peer_id)
        other_skills = skill_service.load_skills(database.connect(second["user"]["tenant_id"]), second["user"]["tenant_id"])
    finally:
        db.close()

    assert {skill.name for skill in admin_skills} == {
        "enterprise-skill", "personal-skill", "agent-skill", "department-skill",
    }
    assert {skill.name for skill in peer_skills} == {"enterprise-skill"}
    assert other_skills == []


def test_import_is_idempotent_and_export_round_trips():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Import Tenant")
    with TestClient(app) as client:
        assert _create(client, account).status_code == 201
        exported = client.get("/api/skills/export", headers=_headers(account))
        assert exported.status_code == 200
        payload = exported.json()
        # 租户还带有默认种入的 web-engineering-guidance（enabled=false），
        # 导出包含全部技能头，因此这里只断言本次创建的技能存在。
        names = [item["name"] for item in payload["skills"]]
        assert "policy-answer" in names
        payload["skills"] = [item for item in payload["skills"] if item["name"] == "policy-answer"]

        skipped = client.post(
            "/api/skills/import",
            headers=_headers(account),
            json={"skills": payload["skills"]},
        )
        assert skipped.status_code == 200
        assert skipped.json() == {"created": 0, "updated": 0, "skipped": 1}

        payload["skills"][0]["content"] = "# 新版本\n\n再给依据。"
        updated = client.post(
            "/api/skills/import",
            headers=_headers(account),
            json={"skills": payload["skills"]},
        )
        assert updated.json() == {"created": 0, "updated": 1, "skipped": 0}

        skill_id = payload["skills"][0].get("id") or client.get(
            "/api/skills", headers=_headers(account)
        ).json()["skills"][0]["id"]
        versions = client.get(f"/api/skills/{skill_id}/versions", headers=_headers(account)).json()
        assert [item["version"] for item in versions] == [2, 1]


def test_preview_uses_actor_scope_and_lexical_match(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    monkeypatch.setenv("IPX_SKILLS_ENABLED", "true")
    account = register_account("Preview Tenant")
    with TestClient(app) as client:
        assert _create(client, account, name="policy-answer", description="贴息 置换 政策").status_code == 201
        _create(client, account, name="ops-answer", description="部署 运维")
        response = client.post(
            "/api/skills/preview",
            headers=_headers(account),
            json={"question": "贴息政策是多少？"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["master_enabled"] is True
        assert [item["name"] for item in body["matches"]] == ["policy-answer"]
        assert body["matches"][0]["score"] > 0

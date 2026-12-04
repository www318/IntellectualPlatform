"""统一能力解析：普通用户目录、显式技能选择与失败原因。"""
from __future__ import annotations

import uuid

from services.agent_runtime import capabilities as capability_service
from services.api import database


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _member(client, account: dict) -> tuple[str, dict]:
    from conftest import issue_token

    tenant_id = account["user"]["tenant_id"]
    user_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'cap-member@example.test','Cap Member','h')",
            (user_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()
    return user_id, {"Authorization": f"Bearer {issue_token(user_id, tenant_id)}"}


def test_capabilities_catalog_is_available_to_non_admin():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Capability Tenant")

    with TestClient(app) as client:
        _, member_headers = _member(client, account)
        response = client.get("/api/capabilities", headers=member_headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert {"skills", "tools", "summary", "generated_at"} <= set(body)
        assert body["summary"]["available"] >= 0
        tool_names = {item["name"] for item in body["tools"]}
        assert "knowledge_search" in tool_names
        knowledge = next(item for item in body["tools"] if item["name"] == "knowledge_search")
        assert knowledge["source"] == "builtin"
        assert knowledge["location"] == "server"
        assert knowledge["status"] in {"available", "requires_approval"}
        # 普通用户能看到技能列表，但默认总开关关闭时必须解释原因。
        guidance = next(item for item in body["skills"]["items"] if item["name"] == "web-engineering-guidance")
        assert guidance["status"] == "unavailable"
        assert any(reason["code"] in {"skills_disabled", "disabled"} for reason in guidance["reasons"])


def test_resolve_explicit_skill_and_version_mismatch(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    monkeypatch.setenv("IPX_SKILLS_ENABLED", "true")
    account = register_account("Resolve Tenant")

    with TestClient(app) as client:
        created = client.post(
            "/api/skills",
            headers=_headers(account),
            json={
                "name": "cap-policy",
                "description": "能力解析测试技能",
                "content": "# 规则\n\n- 先结论后依据。",
            },
        )
        assert created.status_code == 201, created.text
        skill_id = created.json()["id"]

        resolved = client.post(
            "/api/capabilities/resolve",
            headers=_headers(account),
            json={
                "question": "贴息政策怎么回答",
                "skill_selection": {"mode": "explicit", "skill_ids": [skill_id]},
            },
        )
        assert resolved.status_code == 200, resolved.text
        skills = resolved.json()["skills"]
        assert skills["selected"] == [skill_id]
        assert skills["selected_skills"][0]["content_digest"]
        assert "# 规则" in skills["selected_skills"][0]["body"]

        mismatch = client.post(
            "/api/capabilities/resolve",
            headers=_headers(account),
            json={
                "skill_selection": {
                    "mode": "explicit",
                    "skill_ids": [skill_id],
                    "skill_versions": {skill_id: 9},
                },
            },
        )
        assert mismatch.status_code == 200
        mismatch_skills = mismatch.json()["skills"]
        assert mismatch_skills["selected"] == []
        item = next(entry for entry in mismatch_skills["items"] if entry["id"] == skill_id)
        assert any(reason["code"] == "version_mismatch" for reason in item["reasons"])

        missing = client.post(
            "/api/capabilities/resolve",
            headers=_headers(account),
            json={"skill_selection": {"mode": "explicit", "skill_ids": [str(uuid.uuid4())]}},
        )
        assert missing.status_code == 200
        assert any(
            reason["code"] == "not_found"
            for item in missing.json()["skills"]["items"]
            for reason in item["reasons"]
        )


def test_global_switch_blocks_explicit_selection(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    monkeypatch.setenv("IPX_SKILLS_ENABLED", "false")
    account = register_account("Switch Tenant")

    with TestClient(app) as client:
        created = client.post(
            "/api/skills",
            headers=_headers(account),
            json={"name": "cap-off", "description": "关闭开关", "content": "正文"},
        )
        skill_id = created.json()["id"]
        resolved = client.post(
            "/api/capabilities/resolve",
            headers=_headers(account),
            json={"skill_selection": {"mode": "explicit", "skill_ids": [skill_id]}},
        )
        skills = resolved.json()["skills"]
        assert skills["enabled"] is False
        assert skills["selected"] == []
        item = next(entry for entry in skills["items"] if entry["id"] == skill_id)
        assert any(reason["code"] == "skills_disabled" for reason in item["reasons"])


def test_build_context_uses_explicit_skill_and_off_mode(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app
    from services.context_engine.bundle import build_context

    monkeypatch.setenv("IPX_SKILLS_ENABLED", "true")
    account = register_account("Context Skill Tenant")
    tenant_id = account["user"]["tenant_id"]

    with TestClient(app) as client:
        created = client.post(
            "/api/skills",
            headers=_headers(account),
            json={"name": "cap-explicit", "description": "显式技能", "content": "# 显式规则\n\n- 必须遵守。"},
        )
        assert created.status_code == 201, created.text
        skill_id = created.json()["id"]

    db = database.connect(tenant_id)
    try:
        explicit = build_context(
            db, tenant_id, "贴息怎么回答", account["user"]["id"], None,
            skill_selection={"mode": "explicit", "skill_ids": [skill_id], "limit": 2},
        )
        assert any(item.section == "skills" and item.label == "cap-explicit" for item in explicit.items)

        disabled = build_context(
            db, tenant_id, "贴息怎么回答", account["user"]["id"], None,
            skill_selection={"mode": "off"},
        )
        assert not [item for item in disabled.items if item.section == "skills"]
    finally:
        db.close()


def test_device_tool_reports_offline_and_agent_binding(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    monkeypatch.setattr(capability_service, "_online_devices", lambda tenant_id: set())
    account = register_account("Device Tenant")

    with TestClient(app) as client:
        catalog = client.get("/api/capabilities", headers=_headers(account))
        device_tools = [item for item in catalog.json()["tools"] if item["source"] == "device"]
        assert device_tools
        assert all(item["status"] == "unavailable" for item in device_tools)
        assert all(any(reason["code"] == "device_offline" for reason in item["reasons"]) for item in device_tools)

        created_agent = client.post(
            "/api/agents",
            headers=_headers(account),
            json={"name": "cap-empty-agent", "description": "无绑定"},
        )
        assert created_agent.status_code == 201, created_agent.text
        agent_id = created_agent.json()["id"]
        scoped = client.get(f"/api/capabilities?agent_id={agent_id}", headers=_headers(account))
        assert scoped.status_code == 200
        web_search = next(item for item in scoped.json()["tools"] if item["name"] == "web_search")
        assert web_search["status"] == "unavailable"
        assert any(reason["code"] == "not_bound" for reason in web_search["reasons"])

        assert client.get("/api/capabilities?agent_id=" + str(uuid.uuid4()), headers=_headers(account)).status_code == 404

"""Tenant-managed answer skills: API surface and prompt selection."""
from __future__ import annotations

import uuid

from services.agent_runtime import skills as skill_service
from services.api import database
from services.text_terms import terms


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _create_skill(client, account: dict, **overrides):
    body = {
        "name": "policy-answer",
        "description": "当问题涉及贴息、置换、个贷时使用",
        "content": "# 政策类回答规范\n\n- 先给结论，再展开依据。",
        **overrides,
    }
    return client.post("/api/skills", headers=_headers(account), json=body)


def test_skills_are_tenant_scoped_and_admin_only():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api.main import app

    first = register_account("First Tenant")
    second = register_account("Second Tenant")

    with TestClient(app) as client:
        created = _create_skill(client, first)
        assert created.status_code == 201
        skill_id = created.json()["id"]

        listed = client.get("/api/skills", headers=_headers(first))
        assert listed.status_code == 200
        assert [skill["name"] for skill in listed.json()["skills"]] == [
            "policy-answer",
            "web-engineering-guidance",
        ]

        other_list = client.get("/api/skills", headers=_headers(second))
        assert other_list.status_code == 200
        assert [skill["name"] for skill in other_list.json()["skills"]] == ["web-engineering-guidance"]
        assert client.get(f"/api/skills/{skill_id}", headers=_headers(second)).status_code == 404

        tenant_id = first["user"]["tenant_id"]
        outsider = str(uuid.uuid4())
        db = database.connect(tenant_id)
        try:
            db.execute(
                "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'member@example.test','Member','h')",
                (outsider, tenant_id),
            )
            db.commit()
        finally:
            db.close()
        member_token = issue_token(outsider, tenant_id)
        denied = client.get("/api/skills", headers={"Authorization": f"Bearer {member_token}"})
        assert denied.status_code == 403


def test_skill_create_update_delete_and_name_conflict():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("CRUD Tenant")

    with TestClient(app) as client:
        created = _create_skill(client, account)
        assert created.status_code == 201
        skill_id = created.json()["id"]
        assert created.json()["version"] == 1
        assert created.json()["content"].startswith("# 政策类回答规范")

        duplicate = _create_skill(client, account)
        assert duplicate.status_code == 409

        updated = client.patch(
            f"/api/skills/{skill_id}",
            headers=_headers(account),
            json={"description": "新的匹配描述", "enabled": False},
        )
        assert updated.status_code == 200
        assert updated.json()["version"] == 2
        assert updated.json()["enabled"] is False
        assert updated.json()["description"] == "新的匹配描述"

        deleted = client.delete(f"/api/skills/{skill_id}", headers=_headers(account))
        assert deleted.status_code == 204
        assert client.get(f"/api/skills/{skill_id}", headers=_headers(account)).status_code == 404


def test_prompt_injection_uses_only_enabled_skills_of_the_tenant(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Prompt Tenant")
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    monkeypatch.setenv("IPX_SKILLS_ENABLED", "true")
    try:
        with TestClient(app) as client:
            _create_skill(client, account)
            _create_skill(
                client, account, name="disabled-skill",
                description="贴息政策", content="# 不应出现",
            )
            second = _create_skill(
                client, account, name="other-skill",
                description="部署与运维", content="# 运维规范",
            )
            assert second.status_code == 201
            disabled = client.get("/api/skills", headers=_headers(account)).json()["skills"]
            disabled_id = next(skill["id"] for skill in disabled if skill["name"] == "disabled-skill")
            assert client.patch(
                f"/api/skills/{disabled_id}", headers=_headers(account), json={"enabled": False},
            ).status_code == 200

        instructions = skill_service.skill_instructions(db, tenant_id, "贴息政策是多少？")
        assert "# 政策类回答规范" in instructions
        assert "不应出现" not in instructions
        assert "运维规范" not in instructions

        monkeypatch.setenv("IPX_SKILLS_ENABLED", "false")
        assert skill_service.skill_instructions(db, tenant_id, "贴息政策是多少？") == ""
    finally:
        db.close()


def test_terms_split_cjk_into_bigrams():
    assert {"确认", "认弹", "弹窗"} <= terms("确认弹窗")


def test_terms_drop_single_character_stop_words():
    assert terms("的了") == set()
    assert "的" not in terms("确认弹窗的")
    assert "了" not in terms("了")


def test_terms_require_two_characters_for_latin_words():
    assert terms("a") == set()
    assert "ab" in terms("ab")


def test_terms_empty_string_returns_empty_set():
    assert terms("") == set()

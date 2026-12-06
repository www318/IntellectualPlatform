"""不可变技能版本：内容指纹、父版本与发布约束（E2E-06-05-04）。"""
from __future__ import annotations

import uuid

import pytest

from services.api import database
from services.skill_learning import domain


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _create(client, account: dict, **overrides):
    body = {
        "name": "versioned-skill",
        "description": "版本指纹测试",
        "content": "# 第一版\n\n先给结论。",
        "scope": "enterprise",
        "status": "published",
        **overrides,
    }
    return client.post("/api/skills", headers=_headers(account), json=body)


def test_versions_carry_stable_hash_and_parent(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Version Hash")
    with TestClient(app) as client:
        created = _create(client, account)
        assert created.status_code == 201
        skill = created.json()
        skill_id = skill["id"]

        versions = client.get(f"/api/skills/{skill_id}/versions", headers=_headers(account)).json()
        assert len(versions) == 1
        first = versions[0]
        expected = domain.content_hash(
            name=skill["name"], description=skill["description"], content=skill["content"],
            scope=skill["scope"], project_id=None, tools=[],
        )
        assert first["content_hash"] == expected
        assert first["parent_version_id"] is None
        assert first["validation_status"] == "passed"

        updated = client.patch(
            f"/api/skills/{skill_id}",
            headers=_headers(account),
            json={"content": "# 第二版\n\n先给结论，再列依据。"},
        )
        assert updated.status_code == 200
        assert updated.json()["version"] == 2
        versions = client.get(f"/api/skills/{skill_id}/versions", headers=_headers(account)).json()
        assert [item["version"] for item in versions] == [2, 1]
        assert versions[0]["parent_version_id"] == versions[1]["id"]
        assert versions[0]["content_hash"] != versions[1]["content_hash"]

        again = domain.content_hash(
            name=updated.json()["name"], description=updated.json()["description"],
            content=updated.json()["content"], scope=updated.json()["scope"],
            project_id=None, tools=[],
        )
        assert versions[0]["content_hash"] == again

        rolled = client.post(
            f"/api/skills/{skill_id}/rollback",
            headers=_headers(account),
            json={"version": 1},
        )
        assert rolled.status_code == 200
        versions = client.get(f"/api/skills/{skill_id}/versions", headers=_headers(account)).json()
        assert versions[0]["parent_version_id"] == versions[1]["id"]
        assert versions[0]["content_hash"] == versions[2]["content_hash"]


def test_published_versions_are_immutable_in_database():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Immutable")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        created = _create(client, account)
        skill_id = created.json()["id"]
        version = client.get(
            f"/api/skills/{skill_id}/versions", headers=_headers(account),
        ).json()[0]

        db = database.connect(tenant_id)
        try:
            with pytest.raises(Exception):
                db.execute(
                    "UPDATE skill_versions SET content='tampered' WHERE id=? AND tenant_id=?",
                    (version["id"], tenant_id),
                )
            db.rollback()
            with pytest.raises(Exception):
                db.execute(
                    "DELETE FROM skill_versions WHERE id=? AND tenant_id=?",
                    (version["id"], tenant_id),
                )
            db.rollback()
        finally:
            db.close()

        # 删除技能身份仍然允许级联清理历史版本。
        deleted = client.delete(f"/api/skills/{skill_id}", headers=_headers(account))
        assert deleted.status_code == 204


def test_candidate_publishes_new_version_of_existing_skill():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill New Version")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    with TestClient(app) as client:
        created = _create(client, account)
        assert created.status_code == 201
        skill_id = created.json()["id"]
        first_version = client.get(
            f"/api/skills/{skill_id}/versions", headers=_headers(account),
        ).json()[0]

        db = database.connect(tenant_id)
        candidate_id = str(uuid.uuid4())
        try:
            db.execute(
                "INSERT INTO skill_candidates("
                "id,tenant_id,skill_id,dedupe_key,name,description,purpose,steps,required_tools,"
                "content,content_hash,confidence,scope,status,created_by"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?)",
                (
                    candidate_id, tenant_id, skill_id,
                    domain.candidate_dedupe_key("revision", subject=skill_id),
                    "versioned-skill", "新增失败处理", "修订已有技能",
                    [{"order": 1, "action": "先给结论", "tool": "knowledge_search"}],
                    ["knowledge_search"], "# 第三版\n\n先给结论，再列依据，最后说明失败处理。",
                    domain.content_hash(
                        name="versioned-skill", description="新增失败处理",
                        content="# 第三版\n\n先给结论，再列依据，最后说明失败处理。",
                        scope="enterprise", project_id=None, tools=["knowledge_search"],
                    ),
                    0.8, "enterprise", user_id,
                ),
            )
            db.commit()
        finally:
            db.close()

        evaluated = client.post(
            f"/api/learning/candidates/{candidate_id}/evaluate", headers=_headers(account),
        )
        assert evaluated.status_code == 200, evaluated.text
        assert evaluated.json()["status"] == "evaluated"

        published = client.post(
            f"/api/learning/candidates/{candidate_id}/decision",
            headers=_headers(account),
            json={"decision": "publish", "reason": "reviewed revision"},
        )
        assert published.status_code == 200, published.text
        body = published.json()
        assert body["candidate"]["status"] == "published"
        assert body["candidate"]["published_version_id"]
        assert body["skill"]["version"] == 2

        versions = client.get(f"/api/skills/{skill_id}/versions", headers=_headers(account)).json()
        assert [item["version"] for item in versions] == [2, 1]
        assert versions[0]["parent_version_id"] == first_version["id"]
        assert versions[0]["validation_status"] == "passed"
        manifest = client.get(f"/api/skills/{skill_id}", headers=_headers(account)).json()
        assert manifest["version"] == 2

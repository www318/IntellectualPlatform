"""Skill Version 静态验证与评估记录（E2E-06-06）。"""
from __future__ import annotations

import uuid

import pytest

from services.api import database
from services.skill_learning import domain


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _create(client, account: dict, name: str = "evaluated-skill", **overrides):
    body = {
        "name": name,
        "description": "版本验证测试",
        "content": "# 版本一\n\n先给结论。",
        "scope": "enterprise",
        "status": "published",
        **overrides,
    }
    return client.post("/api/skills", headers=_headers(account), json=body)


def _direct_version(
    db, tenant_id: str, skill_id: str, version: int, *,
    parent_version_id: str | None, content_hash: str | None = None,
    name: str = "evaluated-skill", content: str = "# 直插版本\n\n正文。",
) -> dict:
    version_id = str(uuid.uuid4())
    digest = content_hash or domain.content_hash(
        name=name, description="版本验证测试", content=content,
        scope="enterprise", project_id=None, tools=[],
    )
    db.execute(
        "INSERT INTO skill_versions("
        "id,tenant_id,skill_id,version,name,description,content,enabled,scope,status,"
        "source,change_note,content_hash,parent_version_id,validation_status,required_tools"
        ") VALUES(?,?,?,?,?,?,?,TRUE,'enterprise','published','manual','direct test',?,?,'passed','[]')",
        (
            version_id, tenant_id, skill_id, version, name, "版本验证测试", content,
            digest, parent_version_id,
        ),
    )
    db.commit()
    return {"id": version_id, "content_hash": digest}


def test_version_creation_records_passed_evaluation():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Eval Tenant")
    with TestClient(app) as client:
        created = _create(client, account)
        assert created.status_code == 201, created.text
        skill_id = created.json()["id"]

        detail = client.get(
            f"/api/skills/{skill_id}/versions/1", headers=_headers(account),
        ).json()
        assert detail["content_hash"]
        assert detail["required_tools"] == []
        latest = detail["latest_evaluation"]
        assert latest["verdict"] == "passed"
        assert latest["score"] == 1.0
        assert latest["checks"]["hash_integrity"]["passed"] is True
        assert latest["checks"]["parent_lineage"]["passed"] is True
        assert latest["checks"]["scope_target"]["passed"] is True

        evaluations = client.get(
            f"/api/skills/{skill_id}/versions/1/evaluations", headers=_headers(account),
        ).json()
        assert len(evaluations) == 1

        again = client.post(
            f"/api/skills/{skill_id}/versions/1/evaluate", headers=_headers(account),
        )
        assert again.status_code == 200
        assert again.json()["verdict"] == "passed"
        evaluations = client.get(
            f"/api/skills/{skill_id}/versions/1/evaluations", headers=_headers(account),
        ).json()
        assert len(evaluations) == 2


def test_tampered_hash_and_broken_lineage_fail_validation():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Eval Failure")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        first = _create(client, account, "hash-target")
        second = _create(client, account, "lineage-target")
        hash_skill = first.json()["id"]
        lineage_skill = second.json()["id"]
        first_version = client.get(
            f"/api/skills/{hash_skill}/versions/1", headers=_headers(account),
        ).json()

        db = database.connect(tenant_id)
        try:
            _direct_version(
                db, tenant_id, hash_skill, 2,
                parent_version_id=first_version["id"], content_hash="0" * 64,
            )
            _direct_version(
                db, tenant_id, lineage_skill, 2, parent_version_id=None,
            )
        finally:
            db.close()

        tampered = client.post(
            f"/api/skills/{hash_skill}/versions/2/evaluate", headers=_headers(account),
        ).json()
        assert tampered["verdict"] == "failed"
        assert tampered["checks"]["hash_integrity"]["passed"] is False
        assert tampered["checks"]["parent_lineage"]["passed"] is True
        assert tampered["score"] < 1.0

        broken = client.post(
            f"/api/skills/{lineage_skill}/versions/2/evaluate", headers=_headers(account),
        ).json()
        assert broken["verdict"] == "failed"
        assert broken["checks"]["parent_lineage"]["passed"] is False


def test_evaluations_are_append_only():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Eval Immutable")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        created = _create(client, account, "eval-immutable")
        skill_id = created.json()["id"]
        evaluation = client.get(
            f"/api/skills/{skill_id}/versions/1/evaluations", headers=_headers(account),
        ).json()[0]

        db = database.connect(tenant_id)
        try:
            with pytest.raises(Exception):
                db.execute(
                    "UPDATE skill_version_evaluations SET verdict='failed' "
                    "WHERE id=? AND tenant_id=?",
                    (evaluation["id"], tenant_id),
                )
            db.rollback()
            with pytest.raises(Exception):
                db.execute(
                    "DELETE FROM skill_version_evaluations WHERE id=? AND tenant_id=?",
                    (evaluation["id"], tenant_id),
                )
            db.rollback()
        finally:
            db.close()


def test_candidate_publish_preflight_rejects_invalid_content():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Preflight")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    candidate_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO skill_candidates("
            "id,tenant_id,dedupe_key,name,description,purpose,steps,required_tools,content,"
            "content_hash,confidence,scope,status,created_by"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'pending',?)",
            (
                candidate_id, tenant_id, domain.candidate_dedupe_key("preflight", subject=candidate_id),
                "bad-content", "空正文候选", "验证发布门禁",
                [{"order": 1, "action": "先给结论"}], [],
                "", "", 0.8, "enterprise", user_id,
            ),
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        evaluated = client.post(
            f"/api/learning/candidates/{candidate_id}/evaluate", headers=_headers(account),
        )
        assert evaluated.status_code == 200, evaluated.text
        assert evaluated.json()["status"] == "evaluated"

        blocked = client.post(
            f"/api/learning/candidates/{candidate_id}/decision",
            headers=_headers(account),
            json={"decision": "publish"},
        )
        assert blocked.status_code == 422
        assert blocked.json()["detail"]["checks"]["content_structure"]["passed"] is False


def test_rollback_creates_validated_version_with_note():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Skill Rollback Audit")
    with TestClient(app) as client:
        created = _create(client, account, "rollback-audit")
        skill_id = created.json()["id"]
        client.patch(
            f"/api/skills/{skill_id}", headers=_headers(account),
            json={"content": "# 版本二\n\n补充依据。"},
        )

        rolled = client.post(
            f"/api/skills/{skill_id}/rollback", headers=_headers(account),
            json={"version": 1, "change_note": "回滚到已验证版本"},
        )
        assert rolled.status_code == 200, rolled.text
        versions = client.get(
            f"/api/skills/{skill_id}/versions", headers=_headers(account),
        ).json()
        assert [item["version"] for item in versions] == [3, 2, 1]
        head = versions[0]
        assert head["parent_version_id"] == versions[1]["id"]
        assert head["change_note"] == "回滚到已验证版本"

        detail = client.get(
            f"/api/skills/{skill_id}/versions/3", headers=_headers(account),
        ).json()
        assert detail["latest_evaluation"]["verdict"] == "passed"

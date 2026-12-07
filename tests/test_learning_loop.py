"""Learning Loop v1: candidate creation, static evaluation, review and publish."""
from __future__ import annotations

import uuid

from services.api import database


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _completed_run(db, tenant_id: str, user_id: str, agent_id: str, status: str = "completed") -> str:
    run_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,question,status,answer) "
        "VALUES(?,?,?,?,'贴息政策有哪些？',?,'answer')",
        (run_id, tenant_id, user_id, agent_id, status),
    )
    db.execute(
        "INSERT INTO agent_run_steps(id,tenant_id,run_id,step_index,tool_name,status,arguments_json,result_json) "
        "VALUES(?,?,?,1,'knowledge_search','completed','{}','{}')",
        (str(uuid.uuid4()), tenant_id, run_id),
    )
    db.commit()
    return run_id


def test_candidate_is_evaluated_published_and_reused():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Learning Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    with TestClient(app) as client:
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        db = database.connect(tenant_id)
        try:
            run_id = _completed_run(db, tenant_id, user_id, agent_id)
        finally:
            db.close()

        created = client.post(
            "/api/learning/candidates", headers=_headers(account), json={"run_id": run_id},
        )
        assert created.status_code == 201, created.text
        candidate = created.json()["candidate"]
        assert created.json()["created"] is True
        assert candidate["status"] == "evaluated"
        assert candidate["score"] == 1.0
        assert candidate["evaluation"]["checks"]["all_steps_completed"] is True
        candidate_id = candidate["id"]

        duplicate = client.post(
            "/api/learning/candidates", headers=_headers(account), json={"run_id": run_id},
        )
        assert duplicate.status_code == 201
        assert duplicate.json()["created"] is False

        listed = client.get("/api/learning/candidates", headers=_headers(account))
        assert len(listed.json()) == 1

        published = client.post(
            f"/api/learning/candidates/{candidate_id}/decision",
            headers=_headers(account),
            json={"decision": "approved", "reason": "reviewed", "scope": "agent"},
        )
        assert published.status_code == 200, published.text
        body = published.json()
        assert body["candidate"]["status"] == "published"
        skill = body["skill"]
        assert skill["source"] == "learned"
        assert skill["scope"] == "agent"
        assert skill["agent_id"] == agent_id
        assert "knowledge_search" in skill["content"]

        detail = client.get(f"/api/skills/{skill['id']}", headers=_headers(account))
        assert detail.status_code == 200
        assert detail.json()["source"] == "learned"

        again = client.post(
            f"/api/learning/candidates/{candidate_id}/decision",
            headers=_headers(account),
            json={"decision": "approved"},
        )
        assert again.status_code == 409


def test_rejected_candidate_does_not_publish():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Learning Reject Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    with TestClient(app) as client:
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        db = database.connect(tenant_id)
        try:
            run_id = _completed_run(db, tenant_id, user_id, agent_id)
        finally:
            db.close()
        candidate = client.post(
            "/api/learning/candidates", headers=_headers(account), json={"run_id": run_id},
        ).json()["candidate"]
        rejected = client.post(
            f"/api/learning/candidates/{candidate['id']}/decision",
            headers=_headers(account),
            json={"decision": "rejected", "reason": "not reusable"},
        )
        assert rejected.status_code == 200
        assert rejected.json()["status"] == "rejected"
        assert [
            item for item in client.get("/api/skills", headers=_headers(account)).json()["skills"]
            if item["source"] == "learned"
        ] == []


def test_candidate_requires_a_completed_run_with_steps():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Learning Invalid Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    with TestClient(app) as client:
        agent_id = client.get("/api/agents", headers=_headers(account)).json()[0]["id"]
        db = database.connect(tenant_id)
        try:
            run_id = _completed_run(db, tenant_id, user_id, agent_id, status="failed")
        finally:
            db.close()
        response = client.post(
            "/api/learning/candidates", headers=_headers(account), json={"run_id": run_id},
        )
        assert response.status_code == 422

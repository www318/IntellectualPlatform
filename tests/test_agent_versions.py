"""Agent versions pin the configuration a Run actually used."""
from __future__ import annotations

import json

from conftest import register_account


def _account(email: str) -> dict:
    return register_account(tenant_name="Version Tenant", name="Version User", email=email)


def _bearer(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _tools(client, bearer) -> dict[str, str]:
    rows = client.get("/api/tools", headers=bearer).json()
    return {row["name"]: row["tool_id"] for row in rows}


def test_new_configuration_writes_a_version_and_run_pins_it():
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("version@example.test")
        bearer = _bearer(account)
        tools = _tools(client, bearer)
        search_id = tools["knowledge_search"]
        compare_id = tools["compare_versions"]

        created = client.post(
            "/api/agents",
            headers=bearer,
            json={"name": "Versioned Agent", "description": "pins config", "tool_ids": [search_id]},
        )
        assert created.status_code == 201, created.text
        agent_id = created.json()["id"]
        assert created.json()["version"] == 1

        versions = client.get(f"/api/agents/{agent_id}/versions", headers=bearer)
        assert versions.status_code == 200
        assert [item["version"] for item in versions.json()] == [1]

        bound = client.put(
            f"/api/agents/{agent_id}/tools/{compare_id}",
            headers=bearer,
            json={"enabled": True, "requires_approval": False},
        )
        assert bound.status_code == 200
        assert bound.json()["version"] == 2

        kb = client.post("/api/knowledge-bases", headers=bearer, json={"name": "KB", "description": ""})
        run = client.post(
            f"/api/knowledge-bases/{kb.json()['id']}/agent",
            headers=bearer,
            json={"question": "How do we deploy?", "agent_id": agent_id},
        )
        assert run.status_code == 200, run.text

        db = connect(account["user"]["tenant_id"])
        try:
            row = db.execute(
                "SELECT agent_version_id,definition_snapshot FROM agent_runs WHERE id=?",
                (run.json()["run_id"],),
            ).fetchone()
            assert row and row["agent_version_id"]
            versions = client.get(f"/api/agents/{agent_id}/versions", headers=bearer).json()
            latest = versions[0]
            assert row["agent_version_id"] == latest["id"]
            assert latest["version"] == 2
            snapshot = row["definition_snapshot"]
            if isinstance(snapshot, str):
                snapshot = json.loads(snapshot)
            assert snapshot["agent_version"] == 2
            assert {tool["name"] for tool in snapshot["tools"]} == {"knowledge_search", "compare_versions"}
        finally:
            db.close()

        # The same configuration must not create another version on every run.
        again = client.post(
            f"/api/knowledge-bases/{kb.json()['id']}/agent",
            headers=bearer,
            json={"question": "What should we verify?", "agent_id": agent_id},
        )
        assert again.status_code == 200, again.text
        assert [item["version"] for item in client.get(
            f"/api/agents/{agent_id}/versions", headers=bearer,
        ).json()] == [2, 1]


def test_agent_versions_are_tenant_scoped():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        owner = _account("version-owner@example.test")
        stranger = _account("version-stranger@example.test")
        tools = _tools(client, _bearer(owner))
        created = client.post(
            "/api/agents",
            headers=_bearer(owner),
            json={"name": "Scoped Agent", "tool_ids": [tools["knowledge_search"]]},
        )
        assert created.status_code == 201
        response = client.get(
            f"/api/agents/{created.json()['id']}/versions",
            headers=_bearer(stranger),
        )
        assert response.status_code == 404

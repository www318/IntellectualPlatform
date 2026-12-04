"""A2A Agent Registry：登记不产生信任、Card 变更可检出、跨租户隔离。"""
from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from services.a2a import discovery
from services.api import database
from services.api.main import app


def card(**overrides) -> dict:
    value = {
        "name": "Partner Research Agent",
        "description": "External research agent",
        "version": "1.2.0",
        "supportedInterfaces": [
            {"url": "https://partner.example/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
        ],
        "capabilities": {"streaming": True, "pushNotifications": False},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain", "application/json"],
        "skills": [
            {
                "id": "enterprise-research",
                "name": "Enterprise Research",
                "description": "Research enterprise technologies",
                "tags": ["research", "analysis"],
            }
        ],
    }
    value.update(overrides)
    return value


def admin_headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def member_headers(account: dict) -> dict:
    tenant_id = account["user"]["tenant_id"]
    user_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'a2a-member@example.test','A2A Member','h')",
            (user_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()
    return {"Authorization": f"Bearer {issue_token(user_id, tenant_id)}"}


def register(client, account: dict, **overrides) -> dict:
    response = client.post(
        "/api/a2a/agents/register",
        json={
            "card": card(**overrides),
            "source": "partner",
            "source_url": "https://partner.example/.well-known/agent-card.json",
        },
        headers=admin_headers(account),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_registration_requires_tenant_admin():
    account = register_account("A2A Registry Tenant")
    with TestClient(app) as client:
        response = client.post(
            "/api/a2a/agents/register",
            json={"card": card()},
            headers=member_headers(account),
        )
    assert response.status_code == 403


def test_registered_agent_is_stored_but_not_trusted():
    account = register_account("A2A Registry Tenant")
    with TestClient(app) as client:
        result = register(client, account)
        detail = client.get(
            f"/api/a2a/agents/{result['agent_id']}", headers=admin_headers(account)
        ).json()

    assert result["created"] is True
    assert detail["status"] == "discovered"
    assert detail["registration_source"] == "partner"
    assert detail["agent_type"] == "external"
    assert [item["endpoint_url"] for item in detail["interfaces"]] == ["https://partner.example/a2a"]
    assert [item["skill_id"] for item in detail["skills"]] == ["enterprise-research"]
    assert detail["skills"][0]["tags"] == ["research", "analysis"]
    assert detail["card"]["card_json"]["name"] == "Partner Research Agent"
    assert detail["card"]["card_hash"] == result["card_hash"]


def test_invalid_card_is_rejected_with_the_missing_field():
    account = register_account("A2A Registry Tenant")
    with TestClient(app) as client:
        response = client.post(
            "/api/a2a/agents/register",
            json={"card": card(supportedInterfaces=[])},
            headers=admin_headers(account),
        )
    assert response.status_code == 422
    assert "supported_interfaces" in response.json()["detail"]


def test_discovery_registers_untrusted_candidate(monkeypatch):
    account = register_account("A2A Registry Tenant")
    requested: list[str] = []

    async def fake_fetch(url: str, **_):
        requested.append(url)
        return card()

    monkeypatch.setattr(discovery, "fetch_agent_card", fake_fetch)
    with TestClient(app) as client:
        response = client.post(
            "/api/a2a/agents/discover",
            json={"url": "https://partner.example"},
            headers=admin_headers(account),
        )
        detail = client.get(
            f"/api/a2a/agents/{response.json()['agent_id']}", headers=admin_headers(account)
        ).json()

    assert response.status_code == 200, response.text
    assert requested == ["https://partner.example/.well-known/agent-card.json"]
    assert detail["registration_source"] == "discovery"
    assert detail["status"] == "discovered"
    assert detail["card"]["source_url"] == "https://partner.example/.well-known/agent-card.json"


def test_unsafe_discovery_address_is_refused(monkeypatch):
    account = register_account("A2A Registry Tenant")
    with TestClient(app) as client:
        response = client.post(
            "/api/a2a/agents/discover",
            json={"url": "https://127.0.0.1"},
            headers=admin_headers(account),
        )
    assert response.status_code == 400
    assert "不安全" in response.json()["detail"]


def test_refresh_keeps_card_history_and_revokes_trust_on_endpoint_change(monkeypatch):
    account = register_account("A2A Registry Tenant")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        result = register(client, account)
        agent_id = result["agent_id"]
        # 模拟 Trust Center 已经批准过这个 Agent。
        db = database.connect(tenant_id)
        try:
            db.execute("UPDATE a2a_agents SET status='active' WHERE tenant_id=? AND id=?", (tenant_id, agent_id))
            db.commit()
        finally:
            db.close()

        async def fake_fetch(url: str, **_):
            return card(
                version="2.0.0",
                supportedInterfaces=[
                    {"url": "https://moved.example/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
                ],
            )

        monkeypatch.setattr(discovery, "fetch_agent_card", fake_fetch)
        refreshed = client.post(
            f"/api/a2a/agents/{agent_id}/refresh", headers=admin_headers(account)
        ).json()
        detail = client.get(f"/api/a2a/agents/{agent_id}", headers=admin_headers(account)).json()

    assert refreshed["created"] is False
    assert refreshed["card_changed"] is True
    assert refreshed["endpoints_changed"] is True
    # 端点被换掉后不能沿用旧授权。
    assert detail["status"] == "discovered"
    assert [item["endpoint_url"] for item in detail["interfaces"]] == ["https://moved.example/a2a"]

    db = database.connect(tenant_id)
    try:
        versions = db.execute(
            "SELECT count(*) AS total FROM a2a_agent_card_versions WHERE tenant_id=? AND agent_id=?",
            (tenant_id, agent_id),
        ).fetchone()
    finally:
        db.close()
    assert versions["total"] == 2


def test_unchanged_card_refresh_reports_no_change(monkeypatch):
    account = register_account("A2A Registry Tenant")
    with TestClient(app) as client:
        agent_id = register(client, account)["agent_id"]

        async def fake_fetch(url: str, **_):
            return card()

        monkeypatch.setattr(discovery, "fetch_agent_card", fake_fetch)
        refreshed = client.post(
            f"/api/a2a/agents/{agent_id}/refresh", headers=admin_headers(account)
        ).json()

    assert refreshed["card_changed"] is False
    assert refreshed["endpoints_changed"] is False


def test_capability_query_matches_name_description_and_skills():
    account = register_account("A2A Registry Tenant")
    with TestClient(app) as client:
        register(client, account)
        headers = admin_headers(account)
        by_tag = client.get("/api/a2a/agents", params={"query": "analysis"}, headers=headers).json()
        by_name = client.get("/api/a2a/agents", params={"query": "partner research"}, headers=headers).json()
        missing = client.get("/api/a2a/agents", params={"query": "postgresql"}, headers=headers).json()

    assert len(by_tag["agents"]) == 1
    assert len(by_name["agents"]) == 1
    assert missing["agents"] == []


def test_health_check_records_failure_without_changing_trust(monkeypatch):
    account = register_account("A2A Registry Tenant")
    with TestClient(app) as client:
        agent_id = register(client, account)["agent_id"]

        async def failing(url: str, **_):
            raise discovery.DiscoveryError("Agent Card 请求返回 HTTP 503")

        monkeypatch.setattr(discovery, "fetch_agent_card", failing)
        response = client.post(
            f"/api/a2a/agents/{agent_id}/health-check", headers=admin_headers(account)
        ).json()
        detail = client.get(f"/api/a2a/agents/{agent_id}", headers=admin_headers(account)).json()

    assert response["healthy"] is False
    assert "503" in response["error"]
    assert detail["health"]["health_status"] == "unhealthy"
    assert detail["status"] == "discovered"


def test_registry_is_isolated_per_tenant():
    owner = register_account("A2A Owner Tenant")
    other = register_account("A2A Other Tenant")
    with TestClient(app) as client:
        agent_id = register(client, owner)["agent_id"]
        listed = client.get("/api/a2a/agents", headers=admin_headers(other)).json()
        detail = client.get(f"/api/a2a/agents/{agent_id}", headers=admin_headers(other))

    assert listed["agents"] == []
    assert detail.status_code == 404

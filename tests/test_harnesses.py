"""Harness and model registry boundaries.

A harness is an execution framework; a model profile is a model endpoint.
They are configured independently and must not collapse into one record.
"""
from __future__ import annotations

from conftest import register_account


def _account(email: str = "harness@example.test") -> dict:
    return register_account(tenant_name="Harness Tenant", name="Harness User", email=email)


def _auth(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_harness_provider_and_profile_roundtrip():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account()
        headers = _auth(account)

        provider = client.post(
            "/api/model-providers",
            headers=headers,
            json={
                "name": "OpenAI",
                "kind": "openai-compatible",
                "base_url": "https://api.example.test/v1/",
                "auth_ref": "OPENAI_API_KEY",
            },
        )
        assert provider.status_code == 201, provider.text
        assert provider.json()["base_url"] == "https://api.example.test/v1"

        profile = client.post(
            "/api/model-profiles",
            headers=headers,
            json={
                "provider_id": provider.json()["id"],
                "name": "default",
                "model": "test-chat",
                "params": {"temperature": 0.2},
                "context_window": 128000,
            },
        )
        assert profile.status_code == 201, profile.text
        assert profile.json()["provider_name"] == "OpenAI"
        assert profile.json()["params"] == {"temperature": 0.2}

        harness = client.post(
            "/api/harnesses",
            headers=headers,
            json={
                "name": "Native",
                "kind": "native",
                "version": "1",
                "description": "built-in loop",
                "default_model_profile_id": profile.json()["id"],
                "capabilities": ["streaming", "tools", "streaming"],
            },
        )
        assert harness.status_code == 201, harness.text
        body = harness.json()
        assert body["default_model_profile_name"] == "default"
        assert body["capabilities"] == ["streaming", "tools"]

        listed = client.get("/api/harnesses", headers=headers)
        assert listed.status_code == 200
        assert len(listed.json()) == 1

        patched = client.patch(
            f"/api/harnesses/{body['id']}",
            headers=headers,
            json={"capabilities": ["resume"], "enabled": False},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["capabilities"] == ["resume"]
        assert patched.json()["enabled"] is False

        duplicate = client.post(
            "/api/harnesses",
            headers=headers,
            json={"name": "Native", "kind": "native", "version": "1"},
        )
        assert duplicate.status_code == 409


def test_harness_cannot_reference_another_tenants_profile():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        owner = _account("harness-owner@example.test")
        stranger = _account("harness-stranger@example.test")
        headers = _auth(owner)
        provider = client.post(
            "/api/model-providers",
            headers=headers,
            json={"name": "Owner Provider", "base_url": "https://api.example.test"},
        )
        profile = client.post(
            "/api/model-profiles",
            headers=headers,
            json={"provider_id": provider.json()["id"], "name": "owner", "model": "m"},
        )
        assert profile.status_code == 201

        response = client.post(
            "/api/harnesses",
            headers=_auth(stranger),
            json={"name": "Stolen", "kind": "native", "default_model_profile_id": profile.json()["id"]},
        )
        assert response.status_code == 404

        listed = client.get("/api/harnesses", headers=_auth(stranger))
        assert listed.status_code == 200
        assert listed.json() == []

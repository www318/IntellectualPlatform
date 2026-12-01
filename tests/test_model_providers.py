"""Model provider / profile lifecycle: admin-only writes and credential refs only."""
from __future__ import annotations


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_model_provider_and_profile_crud_is_tenant_scoped():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api import database
    from services.api.main import app

    account = register_account("Models Tenant")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        created = client.post("/api/model-providers", headers=_headers(account), json={
            "name": "Local Gateway", "kind": "openai-compatible",
            "base_url": "http://localhost:4000/v1/", "auth_ref": "LOCAL_GATEWAY_KEY",
        })
        assert created.status_code == 201, created.text
        provider = created.json()
        assert provider["base_url"] == "http://localhost:4000/v1"

        updated = client.patch(
            f"/api/model-providers/{provider['id']}",
            headers=_headers(account),
            json={"name": "Local Gateway 2", "status": "disabled", "auth_ref": "GATEWAY_KEY_V2"},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["name"] == "Local Gateway 2"
        assert updated.json()["status"] == "disabled"

        invalid_ref = client.patch(
            f"/api/model-providers/{provider['id']}",
            headers=_headers(account),
            json={"auth_ref": "local key with spaces"},
        )
        assert invalid_ref.status_code == 422

        profile = client.post(
            f"/api/model-providers/{provider['id']}/profiles",
            headers=_headers(account),
            json={"name": "default", "model": "doubao-pro", "context_window": 128000},
        )
        assert profile.status_code == 201, profile.text
        profile_body = profile.json()
        assert profile_body["provider_id"] == provider["id"]
        assert profile_body["provider_name"] == "Local Gateway 2"
        assert profile_body["enabled"] is True

        patched = client.patch(
            f"/api/model-profiles/{profile_body['id']}",
            headers=_headers(account),
            json={"enabled": False, "context_window": 64000},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["enabled"] is False
        assert patched.json()["context_window"] == 64000

        profiles = client.get("/api/model-profiles", headers=_headers(account)).json()
        assert any(item["id"] == profile_body["id"] for item in profiles)

        # 其他租户看不到，也不能改。
        stranger = register_account("Models Stranger")
        assert client.get("/api/model-profiles", headers=_headers(stranger)).json() == []
        assert client.patch(
            f"/api/model-providers/{provider['id']}",
            headers=_headers(stranger),
            json={"name": "hijack"},
        ).status_code == 404

        assert client.delete(f"/api/model-profiles/{profile_body['id']}", headers=_headers(account)).status_code == 204
        assert client.delete(f"/api/model-providers/{provider['id']}", headers=_headers(account)).status_code == 204
        assert client.get("/api/model-providers", headers=_headers(account)).json() == []


def test_model_provider_writes_require_admin():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api import database
    from services.api.main import app

    account = register_account("Models Admin Tenant")
    tenant_id = account["user"]["tenant_id"]
    import uuid

    peer_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'peer-models@example.test','Peer','h')",
            (peer_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()

    peer = {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}
    with TestClient(app) as client:
        assert client.post("/api/model-providers", headers=peer, json={
            "name": "Forbidden", "kind": "custom", "base_url": "", "auth_ref": "",
        }).status_code == 403
        assert client.post(
            "/api/model-providers/00000000-0000-0000-0000-000000000000/profiles",
            headers=peer,
            json={"name": "x", "model": "m"},
        ).status_code == 403

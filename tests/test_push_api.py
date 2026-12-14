"""Mobile push device registration over HTTP.

``POST /api/push/devices`` upserts a device token for the caller (tenant + user);
``DELETE /api/push/devices`` revokes only the caller's rows for that token and is
idempotent. Both routes require authentication and never expose another user's rows.
"""
from __future__ import annotations

import uuid

from testlib import issue_token, register_account


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _add_member(tenant_id: str, *, email: str, display_name: str) -> tuple[str, str]:
    from services.api import database

    db = database.connect(tenant_id)
    try:
        user_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'x')",
            (user_id, tenant_id, email, display_name),
        )
        role = db.execute("SELECT id FROM roles WHERE tenant_id=? AND name='member'", (tenant_id,)).fetchone()
        if role is None:
            role_id = str(uuid.uuid4())
            db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'member')", (role_id, tenant_id))
        else:
            role_id = role["id"]
        db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, user_id, role_id))
        db.commit()
    finally:
        db.close()
    return user_id, issue_token(user_id, tenant_id, roles=["member"])


def _devices(tenant_id: str) -> list[dict]:
    from services.api import database

    db = database.connect(tenant_id)
    try:
        rows = db.execute(
            "SELECT id,tenant_id,user_id,platform,provider,token,created_at,updated_at,revoked_at "
            "FROM mobile_push_devices WHERE tenant_id=? ORDER BY created_at, id",
            (tenant_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        db.close()


def _register(client, headers, *, token: str, platform: str, provider: str | None = None):
    payload = {"token": token, "platform": platform}
    if provider is not None:
        payload["provider"] = provider
    return client.post("/api/push/devices", headers=headers, json=payload)


def test_push_devices_require_auth_and_validate_payload():
    from fastapi.testclient import TestClient

    from services.api.main import app

    owner = register_account("Push Validation Tenant", "Owner", email="owner-push-validation@example.test")
    token = "ExponentPushToken[validation-1]"
    with TestClient(app) as client:
        # Missing / malformed credentials.
        assert _register(client, {}, token=token, platform="ios").status_code == 401
        assert client.request(
            "DELETE", "/api/push/devices", json={"token": token},
        ).status_code == 401
        bad_bearer = {"Authorization": "Bearer not-a-real-token"}
        assert _register(client, bad_bearer, token=token, platform="ios").status_code == 401
        assert client.request(
            "DELETE", "/api/push/devices", headers=bad_bearer, json={"token": token},
        ).status_code == 401

        headers = _headers(owner)
        for payload in (
            {"platform": "ios"},
            {"token": token},
            {"token": "short", "platform": "ios"},
            {"token": "x" * 513, "platform": "ios"},
            {"token": token, "platform": "web"},
            {"token": token, "platform": "ios", "provider": "gcm"},
            {"token": token, "platform": "android", "provider": "unknown"},
        ):
            response = client.post("/api/push/devices", headers=headers, json=payload)
            assert response.status_code == 422, (payload, response.status_code, response.text)
        # DELETE requires the JSON body with a token of valid length.
        assert client.delete("/api/push/devices", headers=headers).status_code == 422
        assert client.request("DELETE", "/api/push/devices", headers=headers, json={}).status_code == 422
        assert client.request(
            "DELETE", "/api/push/devices", headers=headers, json={"token": "short"},
        ).status_code == 422
        assert client.request(
            "DELETE", "/api/push/devices", headers=headers, json={"token": "x" * 513},
        ).status_code == 422
        assert _devices(owner["user"]["tenant_id"]) == []


def test_push_device_upsert_revoke_is_per_user_and_idempotent():
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    owner = register_account("Push Tenant", "Owner", email="owner-push@example.test")
    tenant_id, owner_id = owner["user"]["tenant_id"], owner["user"]["id"]
    member_id, member_token = _add_member(tenant_id, email="member-push@example.test", display_name="Push Member")
    member = {"access_token": member_token, "user": {"id": member_id, "tenant_id": tenant_id}}
    stranger = register_account("Push Stranger", "Stranger", email="owner-push-stranger@example.test")
    other_tenant, other_user = stranger["user"]["tenant_id"], stranger["user"]["id"]

    ios_token = "ExponentPushToken[owner-ios-0001]"
    android_token = "ExponentPushToken[owner-android-0002]"
    with TestClient(app) as client:
        # Default provider is expo; the row is written for the caller.
        first = _register(client, _headers(owner), token=ios_token, platform="ios")
        assert first.status_code == 201, first.text
        first_body = first.json()
        assert set(first_body) == {"id", "platform", "provider"}
        assert first_body["platform"] == "ios"
        assert first_body["provider"] == "expo"
        ios_id = first_body["id"]
        rows = _devices(tenant_id)
        assert len(rows) == 1
        row = rows[0]
        assert str(row["id"]) == ios_id
        assert str(row["tenant_id"]) == tenant_id and str(row["user_id"]) == owner_id
        assert row["platform"] == "ios" and row["provider"] == "expo" and row["token"] == ios_token
        assert row["revoked_at"] is None
        assert row["created_at"] is not None and row["updated_at"] is not None
        created_at, updated_at = row["created_at"], row["updated_at"]

        # Re-registering the same (tenant, user, platform, token) upserts in place:
        # same id, provider updated, timestamps refreshed.
        second = _register(client, _headers(owner), token=ios_token, platform="ios", provider="apns")
        assert second.status_code == 201, second.text
        assert second.json() == {"id": ios_id, "platform": "ios", "provider": "apns"}
        rows = _devices(tenant_id)
        assert len(rows) == 1
        assert rows[0]["provider"] == "apns"
        assert rows[0]["created_at"] == created_at
        assert rows[0]["updated_at"] >= updated_at

        # Same token on another platform is a distinct registration.
        android = _register(client, _headers(owner), token=ios_token, platform="android", provider="fcm")
        assert android.status_code == 201, android.text
        android_id = android.json()["id"]
        assert android.json() == {"id": android_id, "platform": "android", "provider": "fcm"}
        assert android_id != ios_id
        # A third distinct token on the same platform gets its own row.
        other_token = _register(client, _headers(owner), token=android_token, platform="ios")
        assert other_token.status_code == 201, other_token.text
        other_token_id = other_token.json()["id"]
        assert len(_devices(tenant_id)) == 3

        # Another member of the same tenant is a different owner: registering the
        # same token creates a separate row, and their delete cannot remove ours.
        member_row = _register(client, _headers(member), token=ios_token, platform="ios", provider="fcm")
        assert member_row.status_code == 201, member_row.text
        member_row_id = member_row.json()["id"]
        assert member_row_id not in {ios_id, android_id, other_token_id}
        assert len(_devices(tenant_id)) == 4
        member_delete = client.request(
            "DELETE", "/api/push/devices", headers=_headers(member), json={"token": ios_token},
        )
        assert member_delete.status_code == 204, member_delete.text
        assert member_delete.content == b""
        assert {str(r["id"]) for r in _devices(tenant_id)} == {ios_id, android_id, other_token_id}
        # Deleting a token the caller never registered is a silent, idempotent 204.
        assert client.request(
            "DELETE", "/api/push/devices", headers=_headers(member), json={"token": android_token},
        ).status_code == 204
        assert {str(r["id"]) for r in _devices(tenant_id)} == {ios_id, android_id, other_token_id}

        # Revoking deletes only the caller's rows for that exact token, across platforms.
        revoked = client.request(
            "DELETE", "/api/push/devices", headers=_headers(owner), json={"token": ios_token},
        )
        assert revoked.status_code == 204, revoked.text
        assert revoked.content == b""
        remaining = _devices(tenant_id)
        assert [str(r["id"]) for r in remaining] == [other_token_id]
        assert remaining[0]["token"] == android_token
        # Repeating the delete is a no-op 204.
        again = client.request(
            "DELETE", "/api/push/devices", headers=_headers(owner), json={"token": ios_token},
        )
        assert again.status_code == 204
        assert [str(r["id"]) for r in _devices(tenant_id)] == [other_token_id]

        # Re-registering a revoked token creates a fresh active row.
        re_registered = _register(client, _headers(owner), token=ios_token, platform="ios")
        assert re_registered.status_code == 201
        re_id = re_registered.json()["id"]
        assert re_id != ios_id
        db = database.connect(tenant_id)
        try:
            # A stale row marked revoked is revived in place by the upsert, keeping its id.
            db.execute("UPDATE mobile_push_devices SET revoked_at=now() WHERE id=?", (re_id,))
            db.commit()
        finally:
            db.close()
        revived = _register(client, _headers(owner), token=ios_token, platform="ios", provider="apns")
        assert revived.status_code == 201, revived.text
        assert revived.json() == {"id": re_id, "platform": "ios", "provider": "apns"}
        row = next(r for r in _devices(tenant_id) if str(r["id"]) == re_id)
        assert row["revoked_at"] is None
        assert row["provider"] == "apns"

        # Another tenant is independent even for the same token and has its own row.
        other = _register(client, _headers(stranger), token=ios_token, platform="ios")
        assert other.status_code == 201, other.text
        assert other.json()["id"] != re_id
        assert [str(r["id"]) for r in _devices(other_tenant)] == [other.json()["id"]]
        assert [str(r["user_id"]) for r in _devices(other_tenant)] == [other_user]
        owner_ids_before = {str(r["id"]) for r in _devices(tenant_id)}
        assert client.request(
            "DELETE", "/api/push/devices", headers=_headers(stranger), json={"token": ios_token},
        ).status_code == 204
        assert [str(r["id"]) for r in _devices(other_tenant)] == []
        assert {str(r["id"]) for r in _devices(tenant_id)} == owner_ids_before

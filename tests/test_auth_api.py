"""HTTP contracts for the auth / tenant-profile / admin-audit routes.

Identity is the only external dependency: the tests replace the single
``services.api.identity._call`` seam with a scripted fake, so the routes, the
snake_case adaptation and the request validation all run for real. Everything
else goes through PostgreSQL via ``TestClient``.
"""
from __future__ import annotations

import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image

from testlib import issue_token, register_account


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _identity(monkeypatch, handler):
    """Replace only the HTTP transport of the identity client and record calls."""
    from services.api import identity

    calls: list[dict] = []

    def fake_call(method, path, payload=None, headers=None, timeout=10.0):
        calls.append({"method": method, "path": path, "payload": payload, "headers": headers})
        return handler(method, path, payload, headers)

    monkeypatch.setattr(identity, "_call", fake_call)
    return calls


def _java_session(user_id: str, tenant_id: str, *, email: str = "new@example.test", name: str = "New User") -> dict:
    return {
        "accessToken": "access-token-1",
        "refreshToken": "refresh-token-1",
        "tokenType": "Bearer",
        "expiresIn": 3600,
        "user": {"id": user_id, "tenantId": tenant_id, "email": email, "name": name},
    }


def _insert_tenant_user(tenant_id: str, user_id: str, *, email: str, name: str) -> None:
    from services.api import database

    db = database.connect(tenant_id)
    try:
        db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, "Register Tenant", f"reg-{tenant_id[:8]}"))
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'x')",
            (user_id, tenant_id, email, name),
        )
        db.commit()
    finally:
        db.close()


def _add_member(tenant_id: str, *, email: str, display_name: str) -> tuple[str, str]:
    """A non-admin user of an existing tenant, with a directly minted token."""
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


def _json(value):
    return json.loads(value) if isinstance(value, (str, bytes)) else value


# ---------------------------------------------------------------------------
# Identity-forwarded auth routes
# ---------------------------------------------------------------------------


def test_register_forwards_to_identity_and_seeds_default_agent_platform(monkeypatch):
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.identity import IdentityError
    from services.api.main import app

    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    _insert_tenant_user(tenant_id, user_id, email="founder@example.test", name="Founder")

    def handler(method, path, payload, headers):
        if payload["email"] == "taken@example.test":
            raise IdentityError(409, "Email already registered")
        return _java_session(user_id, tenant_id, email=payload["email"], name=payload["name"])

    calls = _identity(monkeypatch, handler)
    with TestClient(app) as client:
        response = client.post("/api/auth/register", json={
            "tenant_name": "Acme Works", "name": "Founder",
            "email": "founder@example.test", "password": "correct horse battery",
        })
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["access_token"] == "access-token-1"
        assert body["refresh_token"] == "refresh-token-1"
        assert body["token_type"] == "bearer"
        assert body["expires_in"] == 3600
        assert body["user"] == {
            "id": user_id, "tenant_id": tenant_id,
            "email": "founder@example.test", "name": "Founder",
        }
        assert body["tenant_slug"].startswith("acme-works-")

        assert len(calls) == 1
        call = calls[0]
        assert call["method"] == "POST" and call["path"] == "/api/v1/auth/register"
        assert call["payload"] == {
            "tenantName": "Acme Works", "tenantSlug": body["tenant_slug"],
            "name": "Founder", "email": "founder@example.test",
            "password": "correct horse battery",
        }
        assert call["headers"] is None

        # Python-side bootstrap: default agent + its built-in tools were seeded
        # for the tenant the identity service returned.
        db = database.connect(tenant_id)
        try:
            agent = db.execute(
                "SELECT id,name,created_by FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'",
                (tenant_id,),
            ).fetchone()
            assert agent is not None and str(agent["created_by"]) == user_id
            assert db.execute(
                "SELECT 1 FROM tool_definitions WHERE tenant_id=? AND name='knowledge_search' AND version='1.0.0'",
                (tenant_id,),
            ).fetchone() is not None
            assert db.execute(
                "SELECT 1 FROM agent_tool_bindings WHERE tenant_id=? AND agent_id=? AND enabled=TRUE",
                (tenant_id, agent["id"]),
            ).fetchone() is not None
        finally:
            db.close()

        # Identity rejections keep their status and detail; nothing is seeded.
        rejected = client.post("/api/auth/register", json={
            "tenant_name": "Taken Works", "name": "Taken",
            "email": "taken@example.test", "password": "correct horse battery",
        })
        assert rejected.status_code == 409
        assert rejected.json()["detail"] == "Email already registered"

        # Request validation happens before any identity call.
        assert client.post("/api/auth/register", json={
            "tenant_name": "Acme", "name": "Bad", "email": "not-an-email", "password": "short",
        }).status_code == 422
        assert client.post("/api/auth/register", json={
            "tenant_name": "Acme", "name": "Bad", "email": "bad@example.test", "password": "short",
        }).status_code == 422
    assert len(calls) == 2, "invalid bodies must be rejected before forwarding"


def test_login_requires_tenant_slug_and_forwards_credentials(monkeypatch):
    from fastapi.testclient import TestClient

    from services.api.identity import IdentityError
    from services.api.main import app

    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())

    def handler(method, path, payload, headers):
        if payload["password"] != "correct horse battery":
            raise IdentityError(401, "Invalid credentials")
        return _java_session(user_id, tenant_id, email=payload["email"], name="Signed In")

    calls = _identity(monkeypatch, handler)
    with TestClient(app) as client:
        missing_slug = client.post("/api/auth/login", json={
            "email": "user@example.test", "password": "correct horse battery",
        })
        assert missing_slug.status_code == 422
        assert missing_slug.json()["detail"] == "tenant_slug is required"
        assert calls == []

        # Email syntax is validated before the route runs.
        assert client.post("/api/auth/login", json={
            "tenant_slug": "acme", "email": "bad", "password": "correct horse battery",
        }).status_code == 422
        assert calls == []

        ok = client.post("/api/auth/login", json={
            "tenant_slug": "acme-1234", "email": "user@example.test", "password": "correct horse battery",
        })
        assert ok.status_code == 200, ok.text
        body = ok.json()
        assert body["access_token"] == "access-token-1"
        assert body["user"] == {
            "id": user_id, "tenant_id": tenant_id,
            "email": "user@example.test", "name": "Signed In",
        }
        assert "tenant_slug" not in body, "login does not invent a slug"
        assert calls[-1]["method"] == "POST" and calls[-1]["path"] == "/api/v1/auth/login"
        assert calls[-1]["payload"] == {
            "tenantSlug": "acme-1234", "email": "user@example.test", "password": "correct horse battery",
        }

        wrong = client.post("/api/auth/login", json={
            "tenant_slug": "acme-1234", "email": "user@example.test", "password": "wrong password!!",
        })
        assert wrong.status_code == 401
        assert wrong.json()["detail"] == "Invalid credentials"


def test_refresh_forwards_the_token_and_propagates_rejections(monkeypatch):
    from fastapi.testclient import TestClient

    from services.api.identity import IdentityError
    from services.api.main import app

    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())

    def handler(method, path, payload, headers):
        if payload["refreshToken"] == "revoked-refresh-token":
            raise IdentityError(401, "Refresh token revoked")
        return _java_session(user_id, tenant_id, email="refresh@example.test", name="Refreshed")

    calls = _identity(monkeypatch, handler)
    with TestClient(app) as client:
        assert client.post("/api/auth/refresh", json={"refresh_token": "short"}).status_code == 422
        assert calls == []

        ok = client.post("/api/auth/refresh", json={"refresh_token": "valid-refresh-token-1"})
        assert ok.status_code == 200, ok.text
        assert ok.json()["access_token"] == "access-token-1"
        assert ok.json()["refresh_token"] == "refresh-token-1"
        assert calls[-1]["method"] == "POST" and calls[-1]["path"] == "/api/v1/auth/refresh"
        assert calls[-1]["payload"] == {"refreshToken": "valid-refresh-token-1"}

        rejected = client.post("/api/auth/refresh", json={"refresh_token": "revoked-refresh-token"})
        assert rejected.status_code == 401
        assert rejected.json()["detail"] == "Refresh token revoked"


def test_logout_and_pairing_code_forward_the_bearer_token(monkeypatch):
    from fastapi.testclient import TestClient

    from services.api.main import app

    account = register_account("Pairing Tenant", "Pairing User")
    token = account["access_token"]
    expiry = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()

    def handler(method, path, payload, headers):
        if path == "/api/v1/auth/pairing-codes":
            return {"code": "PAIR-CODE-1234567890", "expiresAt": expiry, "expiresIn": 300}
        return {}

    calls = _identity(monkeypatch, handler)
    with TestClient(app) as client:
        # Unauthenticated calls never reach the identity service.
        assert client.post("/api/auth/logout").status_code == 401
        assert client.post("/api/auth/pairing-codes").status_code == 401
        assert calls == []

        logged_out = client.post(
            "/api/auth/logout", headers=_bearer(token), json={"refresh_token": "refresh-token-to-revoke"},
        )
        assert logged_out.status_code == 204, logged_out.text
        assert logged_out.content == b""
        assert calls[-1]["method"] == "POST" and calls[-1]["path"] == "/api/v1/auth/logout"
        assert calls[-1]["payload"] == {"refreshToken": "refresh-token-to-revoke"}
        assert calls[-1]["headers"] == {"Authorization": f"Bearer {token}"}

        # The body is optional: without a refresh token only the access token is sent.
        without_body = client.post("/api/auth/logout", headers=_bearer(token))
        assert without_body.status_code == 204, without_body.text
        assert calls[-1]["payload"] == {}

        pairing = client.post("/api/auth/pairing-codes", headers=_bearer(token))
        assert pairing.status_code == 200, pairing.text
        assert pairing.json() == {
            "code": "PAIR-CODE-1234567890", "expires_at": expiry, "expires_in": 300,
        }
        assert calls[-1]["method"] == "POST" and calls[-1]["path"] == "/api/v1/auth/pairing-codes"
        assert calls[-1]["payload"] == {}
        assert calls[-1]["headers"] == {"Authorization": f"Bearer {token}"}


def test_pairing_code_redeem_is_anonymous_and_returns_a_session(monkeypatch):
    from fastapi.testclient import TestClient

    from services.api.identity import IdentityError
    from services.api.main import app

    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())

    def handler(method, path, payload, headers):
        if payload["code"] == "EXPIRED-PAIRING-CODE-1234":
            raise IdentityError(410, "Pairing code expired")
        return _java_session(user_id, tenant_id, email="phone@example.test", name="Phone User")

    calls = _identity(monkeypatch, handler)
    with TestClient(app) as client:
        assert client.post("/api/auth/pairing-codes/redeem", json={"code": "too-short"}).status_code == 422
        assert calls == []

        redeemed = client.post("/api/auth/pairing-codes/redeem", json={"code": "PAIRING-CODE-1234567890"})
        assert redeemed.status_code == 200, redeemed.text
        assert redeemed.json()["access_token"] == "access-token-1"
        assert redeemed.json()["user"]["email"] == "phone@example.test"
        assert calls[-1]["method"] == "POST" and calls[-1]["path"] == "/api/v1/auth/pairing-codes/redeem"
        assert calls[-1]["payload"] == {"code": "PAIRING-CODE-1234567890"}
        assert calls[-1]["headers"] is None

        expired = client.post("/api/auth/pairing-codes/redeem", json={"code": "EXPIRED-PAIRING-CODE-1234"})
        assert expired.status_code == 410
        assert expired.json()["detail"] == "Pairing code expired"


# ---------------------------------------------------------------------------
# Current-user profile and avatar
# ---------------------------------------------------------------------------


def test_me_and_patch_profile_are_scoped_to_the_current_user():
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    owner = register_account("Profile Tenant", "Owner", email="owner-profile@example.test")
    owner_id, tenant_id = owner["user"]["id"], owner["user"]["tenant_id"]
    stranger = register_account("Profile Stranger", "Stranger", email="stranger-profile@example.test")
    stranger_id = stranger["user"]["id"]

    with TestClient(app) as client:
        assert client.get("/api/auth/me").status_code == 401
        unauthenticated_patch = client.patch("/api/auth/me", json={"display_name": "Nope"})
        assert unauthenticated_patch.status_code == 401

        me = client.get("/api/auth/me", headers=_headers(owner))
        assert me.status_code == 200, me.text
        body = me.json()
        assert body["id"] == owner_id
        assert body["tenant_id"] == tenant_id
        assert body["email"] == "owner-profile@example.test"
        assert body["display_name"] == "Owner"
        # Fresh accounts carry the column default (empty string) until a bio is set.
        assert body["bio"] == ""
        assert body["avatar_url"] is None
        assert "avatar_key" not in body
        assert body["roles"] == ["admin"]

        patched = client.patch("/api/auth/me", headers=_headers(owner), json={
            "display_name": "  New Name  ", "bio": "RAG engineer",
        })
        assert patched.status_code == 200, patched.text
        updated = patched.json()
        assert updated["display_name"] == "New Name"
        assert updated["bio"] == "RAG engineer"
        assert updated["avatar_url"] is None
        assert updated["profile_updated_at"] is not None

        db = database.connect(tenant_id)
        try:
            row = db.execute("SELECT display_name,bio FROM users WHERE id=? AND tenant_id=?", (owner_id, tenant_id)).fetchone()
            assert row["display_name"] == "New Name" and row["bio"] == "RAG engineer"
            events = db.execute(
                "SELECT action,resource_type,resource_id,user_id FROM audit_logs WHERE tenant_id=? AND action='profile.update'",
                (tenant_id,),
            ).fetchall()
            assert [(e["action"], e["resource_type"], str(e["resource_id"]), str(e["user_id"])) for e in events] == [
                ("profile.update", "user", owner_id, owner_id),
            ]
        finally:
            db.close()
        # The other tenant's profile is untouched by both the PATCH and its audit.
        other_db = database.connect(stranger["user"]["tenant_id"])
        try:
            other = other_db.execute(
                "SELECT display_name,bio FROM users WHERE id=?", (stranger_id,),
            ).fetchone()
            assert other["display_name"] == "Stranger" and other["bio"] == ""
            assert other_db.execute(
                "SELECT 1 FROM audit_logs WHERE tenant_id=? AND action='profile.update'",
                (stranger["user"]["tenant_id"],),
            ).fetchone() is None
        finally:
            other_db.close()

        # No fields / blank display name are rejected without writing.
        empty = client.patch("/api/auth/me", headers=_headers(owner), json={})
        assert empty.status_code == 422
        assert empty.json()["detail"] == "No profile fields were provided"
        blank = client.patch("/api/auth/me", headers=_headers(owner), json={"display_name": "   "})
        assert blank.status_code == 422
        too_long = client.patch("/api/auth/me", headers=_headers(owner), json={"bio": "x" * 501})
        assert too_long.status_code == 422

        # The other account still sees only its own profile.
        other_me = client.get("/api/auth/me", headers=_headers(stranger))
        assert other_me.status_code == 200
        assert other_me.json()["id"] == stranger_id
        assert other_me.json()["display_name"] == "Stranger"
        assert other_me.json()["roles"] == ["admin"]


def _png(color: str = "red") -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (24, 24), color).save(output, format="PNG")
    return output.getvalue()


def _storage(monkeypatch, *, fail: bool = False):
    from services.api.routers import auth as auth_routes

    stored: list[tuple[str, bytes, str]] = []
    deleted: list[str] = []

    class Storage:
        def put_object(self, *, Bucket, Key, Body, ContentType):
            if fail:
                raise RuntimeError("storage down")
            stored.append((Key, Body, ContentType))

    monkeypatch.setattr(auth_routes.object_storage, "ensure_bucket", lambda: None)
    monkeypatch.setattr(auth_routes.object_storage, "internal_client", lambda: Storage())
    monkeypatch.setattr(auth_routes.object_storage, "bucket_name", lambda: "avatars")
    monkeypatch.setattr(auth_routes.object_storage, "delete_object", deleted.append)
    monkeypatch.setattr(
        auth_routes.object_storage, "presign_get",
        lambda key, *args, **kwargs: f"https://example.test/{key}" if key else None,
    )
    return stored, deleted


def test_avatar_upload_and_delete_over_http(monkeypatch):
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    account = register_account("Avatar Tenant", "Avatar User")
    user_id, tenant_id = account["user"]["id"], account["user"]["tenant_id"]
    stored, deleted = _storage(monkeypatch)

    with TestClient(app) as client:
        assert client.post("/api/auth/me/avatar", files={"file": ("a.png", _png(), "image/png")}).status_code == 401
        assert client.delete("/api/auth/me/avatar").status_code == 401
        assert stored == [] and deleted == []

        # Content validation runs before object storage is touched.
        invalid = client.post(
            "/api/auth/me/avatar", headers=_headers(account),
            files={"file": ("avatar.png", b"<svg onload=alert(1)>", "image/png")},
        )
        assert invalid.status_code == 415
        assert invalid.json()["detail"] == "Avatar must be a valid PNG, JPEG or WebP image"
        mismatch = client.post(
            "/api/auth/me/avatar", headers=_headers(account),
            files={"file": ("avatar.png", _png(), "image/jpeg")},
        )
        assert mismatch.status_code == 415
        oversized = client.post(
            "/api/auth/me/avatar", headers=_headers(account),
            files={"file": ("avatar.png", b"\x89PNG\r\n\x1a\n" + b"x" * (2 * 1024 * 1024), "image/png")},
        )
        assert oversized.status_code == 413
        assert oversized.json()["detail"] == "Avatar exceeds the 2 MB limit"
        assert stored == []

        uploaded = client.post(
            "/api/auth/me/avatar", headers=_headers(account),
            files={"file": ("avatar.png", _png("red"), "image/png")},
        )
        assert uploaded.status_code == 200, uploaded.text
        first_key = stored[0][0]
        assert uploaded.json()["avatar_url"] == f"https://example.test/{first_key}"
        assert first_key.startswith(f"{tenant_id}/avatars/{user_id}/")
        assert first_key.endswith(".webp")
        assert stored[0][2] == "image/webp"
        assert stored[0][1].startswith(b"RIFF")

        db = database.connect(tenant_id)
        try:
            row = db.execute("SELECT avatar_key,avatar_media_type FROM users WHERE id=?", (user_id,)).fetchone()
            assert row["avatar_key"] == first_key and row["avatar_media_type"] == "image/webp"
            actions = [r["action"] for r in db.execute(
                "SELECT action FROM audit_logs WHERE tenant_id=? AND resource_id=? ORDER BY created_at",
                (tenant_id, user_id),
            ).fetchall()]
            assert "profile.avatar.update" in actions
        finally:
            db.close()

        # A second upload replaces the stored object and removes the old key.
        second = client.post(
            "/api/auth/me/avatar", headers=_headers(account),
            files={"file": ("avatar.png", _png("blue"), "image/png")},
        )
        assert second.status_code == 200, second.text
        second_key = stored[1][0]
        assert second_key != first_key
        assert deleted == [first_key]

        removed = client.delete("/api/auth/me/avatar", headers=_headers(account))
        assert removed.status_code == 200, removed.text
        assert removed.json()["avatar_url"] is None
        assert "avatar_key" not in removed.json()
        assert deleted[-1] == second_key
        db = database.connect(tenant_id)
        try:
            assert db.execute("SELECT avatar_key FROM users WHERE id=?", (user_id,)).fetchone()["avatar_key"] is None
        finally:
            db.close()

        # Deleting again is idempotent and does not call storage a second time.
        before = list(deleted)
        again = client.delete("/api/auth/me/avatar", headers=_headers(account))
        assert again.status_code == 200 and again.json()["avatar_url"] is None
        assert deleted == before


def test_avatar_storage_failure_returns_503_without_recording_a_key(monkeypatch):
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    account = register_account("Avatar Failure Tenant", "Avatar Failure User")
    user_id, tenant_id = account["user"]["id"], account["user"]["tenant_id"]
    stored, deleted = _storage(monkeypatch, fail=True)

    with TestClient(app) as client:
        failed = client.post(
            "/api/auth/me/avatar", headers=_headers(account),
            files={"file": ("avatar.png", _png(), "image/png")},
        )
        assert failed.status_code == 503
        assert failed.json()["detail"] == "Avatar storage is unavailable"
        assert stored == [] and deleted == []

    db = database.connect(tenant_id)
    try:
        assert db.execute("SELECT avatar_key FROM users WHERE id=?", (user_id,)).fetchone()["avatar_key"] is None
        assert db.execute(
            "SELECT 1 FROM audit_logs WHERE tenant_id=? AND action='profile.avatar.update'", (tenant_id,),
        ).fetchone() is None
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Tenant admin surface: organizations, departments, users, audit logs
# ---------------------------------------------------------------------------


def test_organization_departments_users_and_audit_admin_surface():
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    owner = register_account("Org Tenant", "Owner", email="owner-org@example.test")
    member_id, member_token = _add_member(owner["user"]["tenant_id"], email="member-org@example.test", display_name="Member")
    tenant_id = owner["user"]["tenant_id"]
    owner_id = owner["user"]["id"]

    # An inactive account is not offered as an identity choice.
    db = database.connect(tenant_id)
    try:
        inactive_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash,status) VALUES(?,?,?,?,'x','disabled')",
            (inactive_id, tenant_id, "zombie-org@example.test", "Zombie"),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    member = {"access_token": member_token, "user": {"id": member_id, "tenant_id": tenant_id}}

    stranger = register_account("Org Stranger", "Stranger", email="owner-stranger@example.test")
    stranger_tenant = stranger["user"]["tenant_id"]

    with TestClient(app) as client:
        # Unauthenticated access to every admin-surface read is rejected.
        for path in ("/api/organizations", "/api/departments", "/api/users", "/api/audit-logs"):
            assert client.get(path).status_code == 401, path

        # Non-admin callers may read organizations/departments but not admin-only routes.
        assert client.get("/api/organizations", headers=_headers(member)).status_code == 200
        assert client.get("/api/departments", headers=_headers(member)).status_code == 200
        for path in ("/api/users", "/api/audit-logs"):
            denied = client.get(path, headers=_headers(member))
            assert denied.status_code == 403, path
            assert denied.json()["detail"] == "Tenant administrator role required"
        denied_create = client.post("/api/organizations", headers=_headers(member), json={"name": "Member Org"})
        assert denied_create.status_code == 403
        assert denied_create.json()["detail"] == "Tenant administrator role required"

        # Create organizations as the tenant admin; duplicate names conflict.
        platform = client.post("/api/organizations", headers=_headers(owner), json={"name": "Platform"})
        assert platform.status_code == 201, platform.text
        platform_id = platform.json()["id"]
        assert platform.json() == {"id": platform_id, "name": "Platform"}
        sales = client.post("/api/organizations", headers=_headers(owner), json={"name": "Sales"})
        assert sales.status_code == 201, sales.text
        duplicate = client.post("/api/organizations", headers=_headers(owner), json={"name": "Platform"})
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"] == "Organization name already exists"
        for bad in ({"name": "x"}, {}, {"name": "y" * 161}):
            assert client.post("/api/organizations", headers=_headers(owner), json=bad).status_code == 422

        # The same organization name is fine in another tenant.
        other_org = client.post("/api/organizations", headers=_headers(stranger), json={"name": "Platform"})
        assert other_org.status_code == 201, other_org.text
        other_org_id = other_org.json()["id"]

        db = database.connect(tenant_id)
        try:
            for name in ("Beta", "Alpha"):
                db.execute(
                    "INSERT INTO departments(id,tenant_id,organization_id,name) VALUES(?,?,?,?)",
                    (str(uuid.uuid4()), tenant_id, platform_id, name),
                )
            db.commit()
        finally:
            db.close()
        other_db = database.connect(stranger_tenant)
        try:
            other_db.execute(
                "INSERT INTO departments(id,tenant_id,organization_id,name) VALUES(?,?,?,?)",
                (str(uuid.uuid4()), stranger_tenant, other_org_id, "Gamma"),
            )
            other_db.commit()
        finally:
            other_db.close()

        listed = client.get("/api/organizations", headers=_headers(owner))
        assert listed.status_code == 200, listed.text
        by_name = {item["name"]: item for item in listed.json()}
        assert set(by_name) == {"Platform", "Sales"}
        assert by_name["Platform"]["department_count"] == 2
        assert by_name["Sales"]["department_count"] == 0
        assert by_name["Platform"]["id"] == platform_id
        assert by_name["Platform"]["tenant_id"] == tenant_id
        assert client.get("/api/organizations", headers=_headers(stranger)).json()[0]["name"] == "Platform"
        assert [o["id"] for o in client.get("/api/organizations", headers=_headers(stranger)).json()] == [other_org_id]

        departments = client.get("/api/departments", headers=_headers(member))
        assert departments.status_code == 200, departments.text
        assert [d["name"] for d in departments.json()] == ["Alpha", "Beta"]
        assert {d["organization_id"] for d in departments.json()} == {platform_id}
        assert all(set(d) == {"id", "name", "organization_id"} for d in departments.json())
        other_departments = client.get("/api/departments", headers=_headers(stranger)).json()
        assert [d["name"] for d in other_departments] == ["Gamma"]

        # Admin directory: active users of this tenant only, sorted by display name.
        users = client.get("/api/users", headers=_headers(owner))
        assert users.status_code == 200, users.text
        assert [u["display_name"] for u in users.json()] == ["Member", "Owner"]
        assert {u["id"] for u in users.json()} == {member_id, owner_id}
        assert all(set(u) == {"id", "email", "display_name"} for u in users.json())
        assert inactive_id not in {u["id"] for u in users.json()}
        assert client.get("/api/users", headers=_headers(stranger)).json()[0]["email"] == "owner-stranger@example.test"

        # Audit log: admin-only, tenant-scoped, details round-trip as JSON.
        audit = client.get("/api/audit-logs", headers=_headers(owner))
        assert audit.status_code == 200, audit.text
        entries = audit.json()
        created = [e for e in entries if e["action"] == "create" and e["resource_type"] == "organization"]
        assert len(created) == 2
        assert {e["resource_id"] for e in created} == {platform_id, sales.json()["id"]}
        platform_entry = next(e for e in created if e["resource_id"] == platform_id)
        assert platform_entry["user_id"] == owner_id
        assert _json(platform_entry["details"]) == {"name": "Platform"}
        assert platform_entry["created_at"] is not None
        # Denied admin attempts were security-audited in the same tenant.
        assert any(e["action"].startswith("security.") for e in entries)
        assert all(e["resource_id"] != other_org_id for e in entries)

        other_audit = client.get("/api/audit-logs", headers=_headers(stranger))
        assert other_audit.status_code == 200
        other_entries = other_audit.json()
        assert other_entries and all(
            e["resource_id"] != platform_id and e["resource_id"] != sales.json()["id"] for e in other_entries
        )
        assert any(e["resource_id"] == other_org_id for e in other_entries)

        assert len(client.get("/api/audit-logs?limit=1", headers=_headers(owner)).json()) == 1
        assert len(client.get("/api/audit-logs?limit=0", headers=_headers(owner)).json()) == 1
        assert client.get("/api/audit-logs?limit=not-a-number", headers=_headers(owner)).status_code == 422
        first_page = client.get("/api/audit-logs?limit=2&offset=0", headers=_headers(owner)).json()
        second_page = client.get("/api/audit-logs?limit=2&offset=2", headers=_headers(owner)).json()
        assert first_page == entries[:2]
        assert second_page == entries[2:4]
        assert client.get("/api/audit-logs?limit=2&offset=100000", headers=_headers(owner)).json() == []
        assert client.get("/api/audit-logs?limit=2&offset=-1", headers=_headers(owner)).status_code == 422

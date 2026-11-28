"""Shared test helpers.

The identity service is the only component that signs access tokens, so tests
mint one directly instead of calling a production issuer: ``issue_token`` mirrors
the claim set Java emits, and ``register_account`` provisions the tenant rows
that Java would normally create. Both live here so a claim-shape change is made
once for the whole suite.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid


def issue_token(user_id: str, tenant_id: str, roles: list[str] | None = None,
                permissions: list[str] | None = None, ttl: int = 3600) -> str:
    """An HS256 token shaped exactly like the Java identity service's."""
    header = _encode({"alg": "HS256", "typ": "JWT"})
    payload = _encode({
        "sub": str(user_id),
        "tenant_id": str(tenant_id),
        "email": f"{user_id}@example.test",
        "roles": list(roles or []),
        "permissions": list(permissions or []),
        "iat": int(time.time()),
        "exp": int(time.time()) + ttl,
    })
    signing_input = f"{header}.{payload}"
    signature = hmac.new(_secret().encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_encode(signature)}"


def register_account(tenant_name: str = "Test Tenant", name: str = "Test User",
                     email: str | None = None) -> dict:
    """Create a tenant with its first administrator, as the identity service does.

    Returns the same snake_case body ``POST /api/auth/register`` exposes.
    """
    from services.api import database

    email = email or f"user-{uuid.uuid4().hex[:10]}@example.test"
    tenant_id, user_id, role_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    slug = f"t-{uuid.uuid4().hex[:8]}"
    db = database.connect()
    try:
        db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, tenant_name, slug))
        database.set_tenant_context(db, tenant_id)
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (user_id, tenant_id, email, name, "not-a-real-hash"),
        )
        db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'admin')", (role_id, tenant_id))
        db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, user_id, role_id))
        database.seed_agent_platform(db, tenant_id, user_id)
        db.commit()
    finally:
        db.close()
    return {
        "access_token": issue_token(user_id, tenant_id),
        "token_type": "bearer",
        "tenant_slug": slug,
        "user": {"id": user_id, "tenant_id": tenant_id, "email": email, "name": name},
    }


def _secret() -> str:
    from services.api.security import secret_key

    return secret_key()


def _encode(value: dict | bytes) -> str:
    raw = value if isinstance(value, bytes) else json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")

"""Client for the identity service, the only component allowed to issue tokens.

The browser still talks to ``/api/auth/*`` and still receives snake_case, but
the API no longer verifies passwords or signs JWTs: registration and login are
forwarded to the Java identity service, and background workers obtain a user
token through the signed internal exchange in ``service_token``. That keeps a
single signing implementation and a single set of claims in the platform.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
import uuid

import httpx

from services.api.secrets import secret

DEFAULT_IDENTITY_URL = "http://127.0.0.1:8081"

#: Maximum age of the timestamp in a service signature (mirrors the Java side).
SERVICE_CLOCK_SKEW_SECONDS = 60


class IdentityError(RuntimeError):
    """The identity service rejected the call or could not be reached."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def base_url() -> str:
    return (os.getenv("IPX_IDENTITY_URL") or DEFAULT_IDENTITY_URL).rstrip("/")


def tenant_slug(tenant_name: str) -> str:
    """Slug the identity service will register, kept unique by a short suffix."""
    slug = re.sub(r"[^a-z0-9]+", "-", tenant_name.lower()).strip("-")[:80]
    return f"{slug or 'tenant'}-{uuid.uuid4().hex[:8]}"


def register(tenant_name: str, name: str, email: str, password: str) -> dict:
    slug = tenant_slug(tenant_name)
    session = _session(_call("POST", "/api/v1/auth/register", {
        "tenantName": tenant_name, "tenantSlug": slug, "name": name,
        "email": email, "password": password,
    }))
    session["tenant_slug"] = slug
    return session


def login(tenant_slug_value: str, email: str, password: str) -> dict:
    return _session(_call("POST", "/api/v1/auth/login", {
        "tenantSlug": tenant_slug_value, "email": email, "password": password,
    }))


def refresh(refresh_token: str) -> dict:
    """Rotate a refresh token; the identity service revokes the consumed one."""
    return _session(_call("POST", "/api/v1/auth/refresh", {"refreshToken": refresh_token}))


def logout(access_token: str, refresh_token: str | None = None) -> None:
    """Revoke the current refresh token; the access token authenticates the call."""
    payload = {"refreshToken": refresh_token} if refresh_token else {}
    _call(
        "POST", "/api/v1/auth/logout", payload,
        headers={"Authorization": f"Bearer {access_token}"},
    )


def create_pairing_code(access_token: str) -> dict:
    """Ask the identity service for a one-time mobile pairing code.

    The caller's own access token is forwarded, so the code is always bound to
    the user who is already signed in on this device.
    """
    body = _call(
        "POST", "/api/v1/auth/pairing-codes", {},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    return {
        "code": str(body.get("code") or ""),
        "expires_at": body.get("expiresAt"),
        "expires_in": body.get("expiresIn"),
    }


def redeem_pairing_code(code: str) -> dict:
    """Exchange a scanned pairing code for a full token session."""
    return _session(_call("POST", "/api/v1/auth/pairing-codes/redeem", {"code": code}))


def service_token(tenant_id: str, user_id: str, timeout: float = 5.0) -> tuple[str, int]:
    """Access token for a worker acting as ``user_id``, plus its lifetime."""
    key = secret("IPX_INTERNAL_HMAC_SECRET")
    if not key:
        raise IdentityError(503, "IPX_INTERNAL_HMAC_SECRET is not configured")
    timestamp = str(int(time.time()))
    body = _call(
        "POST", "/api/v1/internal/tokens",
        {"tenantId": str(tenant_id), "userId": str(user_id)},
        headers={
            "X-IPX-Service-Timestamp": timestamp,
            "X-IPX-Service-Signature": service_signature(key, timestamp, str(tenant_id), str(user_id)),
        },
        timeout=timeout,
    )
    token = str(body.get("accessToken") or "")
    if not token:
        raise IdentityError(502, "Identity service returned no access token")
    return token, int(body.get("expiresIn") or 0)


def service_signature(key: str, timestamp: str, *parts: str) -> str:
    payload = ".".join((timestamp, *parts))
    return hmac.new(key.encode(), payload.encode(), hashlib.sha256).hexdigest()


def _session(body: dict) -> dict:
    """Java camelCase token response translated to the browser's snake_case."""
    user = body.get("user") or {}
    return {
        "access_token": body.get("accessToken", ""),
        "refresh_token": body.get("refreshToken", ""),
        "token_type": str(body.get("tokenType") or "bearer").lower(),
        "expires_in": body.get("expiresIn"),
        "user": {
            "id": user.get("id"),
            "tenant_id": user.get("tenantId"),
            "email": user.get("email"),
            "name": user.get("name"),
        },
    }


def _call(method: str, path: str, payload: dict | None = None,
          headers: dict | None = None, timeout: float = 10.0) -> dict:
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=3.0)) as client:
            response = client.request(method, f"{base_url()}{path}", json=payload, headers=headers)
    except httpx.HTTPError as error:
        raise IdentityError(503, f"Identity service is unavailable: {error}") from error
    if response.status_code >= 400:
        raise IdentityError(response.status_code, _detail(response))
    return response.json() if response.content else {}


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        for key in ("detail", "message", "error", "title"):
            if body.get(key):
                return str(body[key])[:300]
    return response.text[:300] or f"Identity service returned {response.status_code}"

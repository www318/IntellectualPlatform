"""Access-token verification.

Only the identity service mints tokens. This module verifies the HS256 signature
with the shared ``IPX_JWT_SECRET`` and normalises the tenant claim, so a token
issued by Java is accepted by the Python API without a second signing path.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import Header, HTTPException

from services.api.secrets import secret

FALLBACK_SECRET = "development-only-change-me"


def secret_key() -> str:
    """Resolved per call so ``*_FILE`` container secrets work and rotation is possible."""
    return secret("IPX_JWT_SECRET") or secret("IPX_SECRET_KEY", FALLBACK_SECRET)


def decode_token(token: str) -> dict[str, str]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("token shape")
        header_text, payload, signature = parts
        header = json.loads(base64.urlsafe_b64decode(header_text + "=" * (-len(header_text) % 4)))
        if header.get("alg") != "HS256":
            raise ValueError("unsupported algorithm")
        signing_input = f"{header_text}.{payload}"
        expected = hmac.new(secret_key().encode(), signing_input.encode(), hashlib.sha256).digest()
        supplied = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
        if not hmac.compare_digest(expected, supplied):
            raise ValueError("signature")
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if data["exp"] < time.time():
            raise ValueError("expired")
        if "tenant" not in data and "tenant_id" in data:
            data["tenant"] = data["tenant_id"]
        return data
    except (ValueError, KeyError, json.JSONDecodeError):
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from None


def current_user(authorization: str | None = Header(default=None)) -> dict[str, str]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Bearer token required")
    return decode_token(authorization[7:].strip())

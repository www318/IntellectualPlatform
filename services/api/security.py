from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

import bcrypt

from fastapi import Header, HTTPException

from services.api.secrets import secret

FALLBACK_SECRET = "development-only-change-me"


def secret_key() -> str:
    """Resolved per call so ``*_FILE`` container secrets work and rotation is possible."""
    return secret("IPX_JWT_SECRET") or secret("IPX_SECRET_KEY", FALLBACK_SECRET)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, encoded: str) -> bool:
    try:
        if encoded.startswith(("$2a$", "$2b$", "$2y$")):
            return bcrypt.checkpw(password.encode(), encoded.encode())
        salt_text, expected_text = encoded.split("$", 1)
        salt = base64.urlsafe_b64decode(salt_text)
        expected = base64.urlsafe_b64decode(expected_text)
        actual = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def issue_token(user_id: str, tenant_id: str) -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode()).decode().rstrip("=")
    payload = base64.urlsafe_b64encode(json.dumps({"sub": str(user_id), "tenant_id": str(tenant_id), "exp": int(time.time()) + 86400}, separators=(",", ":")).encode()).decode().rstrip("=")
    signing_input = f"{header}.{payload}"
    signature = hmac.new(secret_key().encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"


def decode_token(token: str) -> dict[str, str]:
    try:
        parts = token.split(".")
        if len(parts) == 3:
            header_text, payload, signature = parts
            header = json.loads(base64.urlsafe_b64decode(header_text + "=" * (-len(header_text) % 4)))
            if header.get("alg") != "HS256":
                raise ValueError("unsupported algorithm")
            signing_input = f"{header_text}.{payload}"
        elif len(parts) == 2:  # accept already-issued development tokens during migration
            payload, signature = parts
            signing_input = payload
        else:
            raise ValueError("token shape")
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

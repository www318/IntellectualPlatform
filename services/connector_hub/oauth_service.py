"""OAuth 连接管理：授权 URL、回调换票、刷新与取用。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import uuid
from datetime import UTC, datetime

from packages.connector_hub.oauth import (
    OAuthError,
    OAuthToken,
    TokenCipher,
    authorize_url,
    exchange_code,
    pkce_pair,
    provider,
    refresh,
    secret_key,
)

ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,80}$")


def _public(row) -> dict:
    return {
        "id": str(row["id"]),
        "provider": row["provider"],
        "name": row["name"],
        "client_id_env": row["client_id_env"],
        "client_secret_env": row["client_secret_env"],
        "scopes": row["scopes"],
        "status": row["status"],
        "expires_at": row["expires_at"],
        "last_error": row["last_error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _sign_state(payload: dict) -> str:
    raw = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    ).decode().rstrip("=")
    signature = hmac.new(secret_key().encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{raw}.{signature}"


def decode_state(state: str) -> dict:
    try:
        raw, signature = state.split(".", 1)
    except ValueError as error:
        raise OAuthError("invalid OAuth state") from error
    expected = hmac.new(secret_key().encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(signature, expected):
        raise OAuthError("OAuth state signature does not match")
    padded = raw + "=" * (-len(raw) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded).decode())
    except Exception as error:
        raise OAuthError("invalid OAuth state payload") from error
    if not payload.get("t") or not payload.get("c"):
        raise OAuthError("OAuth state is missing tenant or connection")
    return payload


def _client_credentials(row) -> tuple[str, str]:
    client_id = os.getenv(row["client_id_env"], "").strip()
    client_secret = os.getenv(row["client_secret_env"], "").strip()
    if not client_id or not client_secret:
        raise OAuthError(
            f"OAuth connection requires environment variables {row['client_id_env']} and {row['client_secret_env']}"
        )
    return client_id, client_secret


def _row(db, tenant_id: str, connection_id: str):
    return db.execute(
        "SELECT id,tenant_id,provider,name,client_id_env,client_secret_env,scopes,token_ciphertext,"
        "status,expires_at,pending_verifier,pending_redirect_uri,last_error,created_at,updated_at "
        "FROM oauth_connections WHERE id=? AND tenant_id=?",
        (connection_id, tenant_id),
    ).fetchone()


def create_connection(
    db,
    tenant_id: str,
    user_id: str,
    *,
    provider_name: str,
    name: str,
    client_id_env: str,
    client_secret_env: str,
    scopes: str = "",
) -> dict:
    provider(provider_name)
    name = name.strip()
    if not 1 <= len(name) <= 120:
        raise ValueError("connection name is required")
    for env_name in (client_id_env, client_secret_env):
        if not ENV_NAME.match(env_name or ""):
            raise ValueError("client credential must reference an UPPER_SNAKE_CASE environment variable")
    connection_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO oauth_connections(id,tenant_id,provider,name,client_id_env,client_secret_env,scopes,created_by) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (connection_id, tenant_id, provider_name, name, client_id_env, client_secret_env, scopes, user_id),
    )
    db.commit()
    return _public(_row(db, tenant_id, connection_id))


def list_connections(db, tenant_id: str) -> list[dict]:
    rows = db.execute(
        "SELECT id,tenant_id,provider,name,client_id_env,client_secret_env,scopes,status,expires_at,last_error,created_at,updated_at "
        "FROM oauth_connections WHERE tenant_id=? ORDER BY created_at DESC",
        (tenant_id,),
    ).fetchall()
    return [_public(row) for row in rows]


def delete_connection(db, tenant_id: str, connection_id: str) -> bool:
    result = db.execute(
        "DELETE FROM oauth_connections WHERE id=? AND tenant_id=?",
        (connection_id, tenant_id),
    )
    db.commit()
    return result.rowcount > 0


def begin_authorization(db, tenant_id: str, connection_id: str, redirect_uri: str) -> dict:
    row = _row(db, tenant_id, connection_id)
    if row is None:
        raise ValueError("OAuth connection not found")
    client_id, _ = _client_credentials(row)
    verifier, challenge = pkce_pair()
    state = _sign_state({"t": tenant_id, "c": connection_id, "n": secrets.token_urlsafe(12)})
    db.execute(
        "UPDATE oauth_connections SET pending_verifier=?,pending_redirect_uri=?,status=?,updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (verifier, redirect_uri, "pending" if row["status"] == "revoked" else row["status"], connection_id, tenant_id),
    )
    db.commit()
    scopes = tuple(row["scopes"].split()) if row["scopes"] else None
    url = authorize_url(row["provider"], client_id, redirect_uri, state, challenge, scopes)
    return {"authorize_url": url, "state": state}


def complete_authorization(state: str, code: str, client=None) -> dict:
    from services.api.database import connect

    payload = decode_state(state)
    tenant_id, connection_id = str(payload["t"]), str(payload["c"])
    db = connect(tenant_id)
    try:
        row = _row(db, tenant_id, connection_id)
        if row is None:
            raise ValueError("OAuth connection not found")
        if not row["pending_verifier"]:
            raise OAuthError("OAuth connection has no pending authorization")
        client_id, client_secret = _client_credentials(row)
        token = exchange_code(
            row["provider"], client_id, client_secret, code,
            row["pending_redirect_uri"], row["pending_verifier"], client=client,
        )
        _store_token(db, tenant_id, connection_id, token)
        return _public(_row(db, tenant_id, connection_id))
    except Exception as error:
        db.execute(
            "UPDATE oauth_connections SET status='error',last_error=?,updated_at=now() WHERE id=? AND tenant_id=?",
            (str(error)[:1000], connection_id, tenant_id),
        )
        db.commit()
        raise
    finally:
        db.close()


def _store_token(db, tenant_id: str, connection_id: str, token: OAuthToken) -> None:
    cipher = TokenCipher()
    expires_at = datetime.fromtimestamp(token.expires_at, UTC) if token.expires_at else None
    db.execute(
        "UPDATE oauth_connections SET token_ciphertext=?,status='connected',expires_at=?,last_error='',"
        "pending_verifier='',pending_redirect_uri='',updated_at=now() WHERE id=? AND tenant_id=?",
        (cipher.encrypt(token), expires_at, connection_id, tenant_id),
    )
    db.commit()


def access_token(db, tenant_id: str, connection_id: str, client=None) -> str:
    row = _row(db, tenant_id, connection_id)
    if row is None:
        raise ValueError("OAuth connection not found")
    if not row["token_ciphertext"]:
        raise OAuthError("OAuth connection is not authorized")
    token = TokenCipher().decrypt(row["token_ciphertext"])
    if not token.expired:
        return token.access_token
    client_id, client_secret = _client_credentials(row)
    refreshed = refresh(row["provider"], client_id, client_secret, token, client=client)
    _store_token(db, tenant_id, connection_id, refreshed)
    return refreshed.access_token


def refresh_connection(db, tenant_id: str, connection_id: str, client=None) -> dict:
    access_token(db, tenant_id, connection_id, client=client)
    return _public(_row(db, tenant_id, connection_id))

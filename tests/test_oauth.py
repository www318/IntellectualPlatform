"""OAuth 连接：PKCE、令牌加密、刷新与回调。"""
from __future__ import annotations

import time
import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from packages.connector_hub.oauth import (
    OAuthError,
    OAuthToken,
    TokenCipher,
    authorize_url,
    exchange_code,
    pkce_pair,
)
from services.api import database
from services.connector_hub import oauth_service


def test_token_cipher_roundtrip_and_tamper_detection():
    cipher = TokenCipher("x" * 32)
    token = OAuthToken("access-1", "refresh-1", expires_at=time.time() + 3600)
    encrypted = cipher.encrypt(token)
    assert "access-1" not in encrypted
    assert cipher.decrypt(encrypted).access_token == "access-1"
    with pytest.raises(OAuthError):
        cipher.decrypt(encrypted[:-4] + "AAAA")


def test_authorize_url_contains_pkce_and_provider_params():
    verifier, challenge = pkce_pair()
    assert len(verifier) >= 43 and len(challenge) >= 43
    url = authorize_url("github", "client-1", "https://app.example/callback", "state-1", challenge, ("repo",))
    query = parse_qs(urlparse(url).query)
    assert query["client_id"] == ["client-1"]
    assert query["state"] == ["state-1"]
    assert query["code_challenge"] == [challenge]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["repo"]


def test_exchange_code_posts_verifier_and_parses_tokens():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={
            "access_token": "access-1", "refresh_token": "refresh-1",
            "token_type": "bearer", "scope": "repo", "expires_in": 3600,
        })

    client = httpx.Client(transport=httpx.MockTransport(handler))
    token = exchange_code("github", "client-1", "secret", "code-1", "https://app/cb", "verifier-1", client=client)

    assert token.access_token == "access-1" and token.refresh_token == "refresh-1"
    body = parse_qs(seen[0].content.decode())
    assert body["grant_type"] == ["authorization_code"]
    assert body["code_verifier"] == ["verifier-1"]
    assert seen[0].headers["accept"] == "application/json"


def _tenant():
    from conftest import register_account

    account = register_account("OAuth Tenant")
    db = database.connect(account["user"]["tenant_id"])
    return account, db


def _token_client(access="access-1", refresh="refresh-1") -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "access_token": access, "refresh_token": refresh, "expires_in": 3600, "scope": "repo",
        })

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_authorization_flow_encrypts_tokens_and_supports_refresh(monkeypatch):
    account, db = _tenant()
    tenant_id = account["user"]["tenant_id"]
    monkeypatch.setenv("IPX_OAUTH_GITHUB_ID", "client-1")
    monkeypatch.setenv("IPX_OAUTH_GITHUB_SECRET", "secret-1")
    connection = oauth_service.create_connection(
        db, tenant_id, account["user"]["id"],
        provider_name="github", name="GitHub",
        client_id_env="IPX_OAUTH_GITHUB_ID", client_secret_env="IPX_OAUTH_GITHUB_SECRET",
        scopes="repo read:org",
    )

    begin = oauth_service.begin_authorization(db, tenant_id, connection["id"], "https://app.example/callback")
    assert begin["authorize_url"].startswith("https://github.com/login/oauth/authorize?")
    connected = oauth_service.complete_authorization(begin["state"], "code-1", client=_token_client())

    assert connected["status"] == "connected"
    row = db.execute("SELECT token_ciphertext,status FROM oauth_connections WHERE id=?", (connection["id"],)).fetchone()
    assert row["status"] == "connected" and "access-1" not in row["token_ciphertext"]
    assert oauth_service.access_token(db, tenant_id, connection["id"]) == "access-1"

    expired = OAuthToken("old", "refresh-1", expires_at=time.time() - 10)
    db.execute(
        "UPDATE oauth_connections SET token_ciphertext=?,status='connected' WHERE id=? AND tenant_id=?",
        (TokenCipher().encrypt(expired), connection["id"], tenant_id),
    )
    db.commit()
    assert oauth_service.access_token(db, tenant_id, connection["id"], client=_token_client("new-access", "refresh-2")) == "new-access"


def test_tampered_state_is_rejected(monkeypatch):
    account, db = _tenant()
    tenant_id = account["user"]["tenant_id"]
    monkeypatch.setenv("IPX_OAUTH_GITHUB_ID", "client-1")
    monkeypatch.setenv("IPX_OAUTH_GITHUB_SECRET", "secret-1")
    connection = oauth_service.create_connection(
        db, tenant_id, account["user"]["id"],
        provider_name="github", name="GitHub",
        client_id_env="IPX_OAUTH_GITHUB_ID", client_secret_env="IPX_OAUTH_GITHUB_SECRET",
    )
    state = oauth_service.begin_authorization(db, tenant_id, connection["id"], "https://app/cb")["state"]
    with pytest.raises(OAuthError):
        oauth_service.complete_authorization(state[:-1] + ("0" if state[-1] != "0" else "1"), "code", client=_token_client())


def test_callback_returns_html_and_does_not_leak_tokens(monkeypatch):
    from fastapi.testclient import TestClient
    from services.api.main import app
    from services.api.routers import oauth as oauth_router

    monkeypatch.setattr(
        oauth_router.oauth_service, "complete_authorization",
        lambda state, code: {"provider": "github", "name": "GitHub"},
    )
    with TestClient(app) as client:
        response = client.get("/api/oauth/callback", params={"code": "c", "state": "s"})
    assert response.status_code == 200
    assert "OAuth 授权完成" in response.text
    assert "access_token" not in response.text

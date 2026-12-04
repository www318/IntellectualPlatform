"""A2A 身份与信任的纯逻辑部分：Card 实质性指纹、入站令牌校验、出站取令牌。"""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from services.a2a import identity, oauth, protocol
from services.a2a.discovery import DiscoveryError


def card(**overrides) -> dict:
    value = {
        "name": "Partner Research Agent",
        "description": "External research agent",
        "version": "1.2.0",
        "iconUrl": "https://partner.example/icon.png",
        "supportedInterfaces": [
            {"url": "https://partner.example/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
        ],
        "capabilities": {"streaming": True},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [
            {"id": "enterprise-research", "name": "Enterprise Research",
             "description": "Research enterprise technologies", "tags": ["research"]}
        ],
    }
    value.update(overrides)
    return value


class _Cursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _FakeDb:
    """按调用顺序返回预设行；身份与凭证查询都是单行读取。"""

    def __init__(self, *rows):
        self.rows = list(rows)
        self.statements: list[tuple[str, tuple]] = []

    def execute(self, sql, params=()):
        self.statements.append((sql, tuple(params)))
        return _Cursor(self.rows.pop(0) if self.rows else None)


@pytest.fixture(scope="module")
def signing():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    entry = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    entry["kid"] = "k1"
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return {"pem": pem, "jwks": {"keys": [entry]}}


def organization(**overrides) -> dict:
    row = {
        "id": "org-1",
        "slug": "partner-b",
        "issuer": "https://b.example",
        "status": "active",
        "jwks_json": {"keys": []},
        "allowed_audiences": [],
    }
    row.update(overrides)
    return row


def token(signing, **claims) -> str:
    payload = {
        "iss": "https://b.example",
        "sub": "svc-b",
        "aud": "https://ipx.example/a2a",
        "iat": int(time.time()),
        "exp": int(time.time()) + 600,
        "jti": "token-1",
    }
    payload.update(claims)
    return jwt.encode(payload, signing["pem"], algorithm="RS256", headers={"kid": "k1"})


# --------------------------------------------------------------------------- #
# Card 实质性指纹
# --------------------------------------------------------------------------- #

def test_cosmetic_card_changes_do_not_change_the_material_fingerprint():
    before = protocol.material_fingerprint(card())
    after = protocol.material_fingerprint(
        card(description="Rewritten marketing copy", iconUrl="https://partner.example/new.png",
             documentationUrl="https://partner.example/docs")
    )
    assert before == after
    assert protocol.material_changes(card(), card(description="Rewritten")) == []


@pytest.mark.parametrize("overrides, expected", [
    ({"skills": [{"id": "db-tuning", "name": "DB", "description": "Tune", "tags": ["db"]}]}, "Skill 集合"),
    ({"supportedInterfaces": [{"url": "https://moved.example/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}]}, "Endpoint / 协议版本"),
    ({"supportedInterfaces": [{"url": "https://partner.example/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.1"}]}, "Endpoint / 协议版本"),
    ({"name": "Renamed Agent"}, "Agent 身份"),
    ({"securitySchemes": {"oauth": {"oauth2SecurityScheme": {}}}}, "安全声明"),
])
def test_material_changes_report_the_affected_dimension(overrides, expected):
    changes = protocol.material_changes(card(), card(**overrides))
    assert expected in changes


# --------------------------------------------------------------------------- #
# 入站令牌校验
# --------------------------------------------------------------------------- #

def test_valid_token_resolves_the_organization_identity(signing):
    db = _FakeDb(organization(jwks_json=signing["jwks"]))
    context = identity.validate_access_token(
        db, tenant_id="t1", token=token(signing), audience="https://ipx.example/a2a"
    )
    assert context.organization_id == "org-1"
    assert context.subject == "svc-b"
    assert context.token_id == "token-1"


def test_expired_token_is_rejected(signing):
    db = _FakeDb(organization(jwks_json=signing["jwks"]))
    expired = token(signing, exp=int(time.time()) - 60, iat=int(time.time()) - 660)
    with pytest.raises(identity.IdentityError, match="过期"):
        identity.validate_access_token(db, tenant_id="t1", token=expired,
                                       audience="https://ipx.example/a2a")


def test_wrong_audience_is_rejected(signing):
    db = _FakeDb(organization(jwks_json=signing["jwks"]))
    with pytest.raises(identity.IdentityError, match="受众"):
        identity.validate_access_token(db, tenant_id="t1", token=token(signing),
                                       audience="https://other.example/a2a")


def test_unknown_issuer_is_rejected(signing):
    db = _FakeDb(None)
    with pytest.raises(identity.IdentityError, match="未登记的签发者"):
        identity.validate_access_token(db, tenant_id="t1", token=token(signing),
                                       audience="https://ipx.example/a2a")


def test_internal_hs256_token_can_never_pass(signing):
    """内部 JWT 是 HS256；跨组织入口接受它就等于两条身份路径互相冒充。"""
    internal = jwt.encode(
        {"iss": "https://b.example", "sub": "u", "aud": "https://ipx.example/a2a",
         "iat": int(time.time()), "exp": int(time.time()) + 600},
        "internal-secret", algorithm="HS256",
    )
    db = _FakeDb(organization(jwks_json=signing["jwks"]))
    with pytest.raises(identity.IdentityError, match="不支持的签名算法"):
        identity.validate_access_token(db, tenant_id="t1", token=internal,
                                       audience="https://ipx.example/a2a")


def test_revoked_organization_token_is_rejected(signing):
    db = _FakeDb(organization(jwks_json=signing["jwks"], status="revoked"))
    with pytest.raises(identity.IdentityError, match="revoked"):
        identity.validate_access_token(db, tenant_id="t1", token=token(signing),
                                       audience="https://ipx.example/a2a")


def test_token_for_unknown_key_id_is_rejected(signing):
    db = _FakeDb(organization(jwks_json={"keys": [{"kty": "RSA", "kid": "other", "n": "AQAB", "e": "AQAB"}]}))
    with pytest.raises(identity.IdentityError, match="kid"):
        identity.validate_access_token(db, tenant_id="t1", token=token(signing),
                                       audience="https://ipx.example/a2a")


def test_missing_scope_is_rejected(signing):
    db = _FakeDb(organization(jwks_json=signing["jwks"]))
    with pytest.raises(identity.IdentityError, match="缺少授权范围"):
        identity.validate_access_token(db, tenant_id="t1", token=token(signing, scope="a2a.read"),
                                       audience="https://ipx.example/a2a",
                                       required_scopes=("a2a.invoke",))


def test_long_lived_token_is_rejected(signing):
    now = int(time.time())
    db = _FakeDb(organization(jwks_json=signing["jwks"]))
    with pytest.raises(identity.IdentityError, match="有效期"):
        identity.validate_access_token(
            db, tenant_id="t1", token=token(signing, iat=now, exp=now + 86400),
            audience="https://ipx.example/a2a",
        )


def test_agent_claim_must_belong_to_the_organization(signing):
    db = _FakeDb(organization(jwks_json=signing["jwks"]), None)
    with pytest.raises(identity.IdentityError, match="不属于该组织"):
        identity.validate_access_token(db, tenant_id="t1", token=token(signing, agent_id="agent-9"),
                                       audience="https://ipx.example/a2a")


# --------------------------------------------------------------------------- #
# 出站取令牌
# --------------------------------------------------------------------------- #

def test_client_credentials_request_carries_secret_in_body_only(monkeypatch):
    monkeypatch.setenv("IPX_A2A_PARTNER_B_SECRET", "super-secret")
    db = _FakeDb(
        {"id": "client-1", "client_id": "ipx-client", "token_endpoint": "https://b.example/token",
         "status": "active", "scopes": ["a2a.invoke"]},
        {"id": "cred-1", "secret_ref": "IPX_A2A_PARTNER_B_SECRET"},
    )
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"access_token": "tok", "token_type": "Bearer", "expires_in": 300})

    from services.web_search import security

    monkeypatch.setattr(security.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    result = asyncio.run(oauth.fetch_client_credentials_token(
        db, tenant_id="t1", oauth_client_id="client-1", transport=httpx.MockTransport(handler)
    ))
    assert result["access_token"] == "tok"
    assert "super-secret" not in seen["url"]
    assert "client_secret=super-secret" in seen["body"]
    assert "grant_type=client_credentials" in seen["body"]


def test_insecure_token_endpoint_is_refused():
    db = _FakeDb(
        {"id": "client-1", "client_id": "ipx-client", "token_endpoint": "http://b.example/token",
         "status": "active", "scopes": []},
        {"id": "cred-1", "secret_ref": "IPX_A2A_PARTNER_B_SECRET"},
    )
    with pytest.raises(oauth.OAuthError, match="不安全"):
        asyncio.run(oauth.fetch_client_credentials_token(db, tenant_id="t1", oauth_client_id="client-1"))


def test_missing_injected_secret_is_reported(monkeypatch):
    monkeypatch.delenv("IPX_A2A_PARTNER_B_SECRET", raising=False)
    from services.web_search import security

    monkeypatch.setattr(security.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    db = _FakeDb(
        {"id": "client-1", "client_id": "ipx-client", "token_endpoint": "https://b.example/token",
         "status": "active", "scopes": []},
        {"id": "cred-1", "secret_ref": "IPX_A2A_PARTNER_B_SECRET"},
    )
    with pytest.raises(identity.IdentityError, match="未注入"):
        asyncio.run(oauth.fetch_client_credentials_token(db, tenant_id="t1", oauth_client_id="client-1"))


def test_discovery_and_token_endpoint_share_the_same_outbound_guard():
    """出站校验只有一份实现，避免两处规则漂移。"""
    from services.a2a import discovery

    assert discovery.assert_safe_https.__module__ == "services.a2a.discovery"
    with pytest.raises(DiscoveryError):
        asyncio.run(discovery.fetch_agent_card("https://10.1.2.3/.well-known/agent-card.json"))

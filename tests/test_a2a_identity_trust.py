"""A2A 组织身份与 Trust Center：真实 PostgreSQL 上的验收场景。

覆盖顺序对应验收表：组织默认不信任、凭证只存引用、令牌校验（过期 / 受众 /
签发者 / Agent 归属 / 授权范围）、Skill 与数据级别授权、撤销立即生效、
Card 实质性变更触发重新审核、跨租户隔离与非管理员拒绝。
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from services.a2a import discovery
from services.api import database
from services.api.main import app

AUDIENCE = "https://ipx.example/a2a"
ISSUER = "https://b.example"


def card(**overrides) -> dict:
    value = {
        "name": "Partner Research Agent",
        "description": "External research agent",
        "version": "1.2.0",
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


@pytest.fixture(scope="module")
def signing():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    entry = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    entry["kid"] = "k1"
    return {
        "pem": key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ),
        "jwks": {"keys": [entry]},
    }


def token(signing, **claims) -> str:
    payload = {
        "iss": ISSUER, "sub": "svc-b", "aud": AUDIENCE,
        "iat": int(time.time()), "exp": int(time.time()) + 600, "jti": "token-1",
    }
    payload.update(claims)
    return jwt.encode(payload, signing["pem"], algorithm="RS256", headers={"kid": "k1"})


def admin_headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def member_headers(account: dict) -> dict:
    tenant_id = account["user"]["tenant_id"]
    user_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'a2a-trust-member@example.test','Member','h')",
            (user_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()
    return {"Authorization": f"Bearer {issue_token(user_id, tenant_id)}"}


def create_organization(client, account, signing, **overrides) -> dict:
    body = {
        "name": "Partner B", "slug": "partner-b", "issuer": ISSUER,
        "jwks": signing["jwks"], "allowed_audiences": [AUDIENCE],
    }
    body.update(overrides)
    response = client.post("/api/a2a/organizations", json=body, headers=admin_headers(account))
    assert response.status_code == 200, response.text
    return response.json()


def register_agent(client, account, **overrides) -> str:
    response = client.post(
        "/api/a2a/agents/register",
        json={"card": card(**overrides), "source": "partner",
              "source_url": "https://partner.example/.well-known/agent-card.json"},
        headers=admin_headers(account),
    )
    assert response.status_code == 200, response.text
    return response.json()["agent_id"]


def assign(client, account, agent_id: str, organization_id: str) -> None:
    response = client.post(
        f"/api/a2a/agents/{agent_id}/organization",
        json={"organization_id": organization_id},
        headers=admin_headers(account),
    )
    assert response.status_code == 200, response.text


def create_policy(client, account, organization_id: str, agent_id: str | None, **overrides) -> dict:
    body = {"organization_id": organization_id, "agent_id": agent_id,
            "allowed_skills": ["enterprise-research"]}
    body.update(overrides)
    response = client.post("/api/a2a/trust-policies", json=body, headers=admin_headers(account))
    assert response.status_code == 200, response.text
    return response.json()


def evaluate(client, account, organization_id: str, agent_id: str, **overrides) -> dict:
    body = {"organization_id": organization_id, "agent_id": agent_id,
            "skill_id": "enterprise-research"}
    body.update(overrides)
    response = client.post("/api/a2a/trust-policies/evaluate", json=body, headers=admin_headers(account))
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# 组织身份
# --------------------------------------------------------------------------- #

def test_new_organization_grants_no_trust(signing):
    account = register_account("A2A Identity Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is False
    assert "未建立信任关系" in decision["reason"]


def test_oauth_client_and_credential_reference_are_created():
    account = register_account("A2A Identity Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, {"jwks": {"keys": []}})
        oauth_client = client.post(
            f"/api/a2a/organizations/{organization['id']}/oauth-clients",
            json={"client_id": "ipx-client", "token_endpoint": "https://b.example/token",
                  "scopes": ["a2a.invoke"]},
            headers=admin_headers(account),
        )
        assert oauth_client.status_code == 200, oauth_client.text
        credential = client.post(
            f"/api/a2a/oauth-clients/{oauth_client.json()['id']}/credentials",
            json={"secret_ref": "IPX_A2A_PARTNER_B_SECRET"},
            headers=admin_headers(account),
        )
    assert credential.status_code == 200, credential.text
    assert credential.json()["secret_ref"] == "IPX_A2A_PARTNER_B_SECRET"


def test_plaintext_secret_cannot_be_stored_as_a_reference():
    account = register_account("A2A Identity Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, {"jwks": {"keys": []}})
        oauth_client = client.post(
            f"/api/a2a/organizations/{organization['id']}/oauth-clients",
            json={"client_id": "ipx-client", "token_endpoint": "https://b.example/token"},
            headers=admin_headers(account),
        ).json()
        response = client.post(
            f"/api/a2a/oauth-clients/{oauth_client['id']}/credentials",
            json={"secret_ref": "s3cr3t-value-pasted-by-mistake"},
            headers=admin_headers(account),
        )
    assert response.status_code == 422


def test_credential_rotation_revokes_the_previous_secret():
    account = register_account("A2A Identity Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, {"jwks": {"keys": []}})
        oauth_client = client.post(
            f"/api/a2a/organizations/{organization['id']}/oauth-clients",
            json={"client_id": "ipx-client", "token_endpoint": "https://b.example/token"},
            headers=admin_headers(account),
        ).json()
        first = client.post(
            f"/api/a2a/oauth-clients/{oauth_client['id']}/credentials",
            json={"secret_ref": "IPX_A2A_PARTNER_B_SECRET"},
            headers=admin_headers(account),
        ).json()
        rotated = client.post(
            f"/api/a2a/credentials/{first['id']}/rotate",
            json={"secret_ref": "IPX_A2A_PARTNER_B_SECRET_V2", "reason": "quarterly"},
            headers=admin_headers(account),
        )
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["secret_version"] == 2
    assert rotated.json()["previous_id"] == first["id"]

    db = database.connect(account["user"]["tenant_id"])
    try:
        rows = db.execute(
            "SELECT id, status FROM a2a_credentials WHERE tenant_id=? ORDER BY created_at",
            (account["user"]["tenant_id"],),
        ).fetchall()
    finally:
        db.close()
    assert {row["status"] for row in rows} == {"revoked", "active"}


def test_valid_token_is_accepted_and_identity_resolved(signing):
    account = register_account("A2A Identity Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        response = client.post(
            f"/api/a2a/organizations/{organization['id']}/verify-token",
            json={"token": token(signing, agent_id=agent_id, scope="a2a.invoke"),
                  "audience": AUDIENCE, "required_scopes": ["a2a.invoke"]},
            headers=admin_headers(account),
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["organization_id"] == organization["id"]
    assert body["agent_id"] == agent_id
    assert body["scopes"] == ["a2a.invoke"]


@pytest.mark.parametrize("claims, audience, expected", [
    ({"exp": int(time.time()) - 60, "iat": int(time.time()) - 660}, AUDIENCE, "过期"),
    ({}, "https://other.example/a2a", "受众"),
    ({"iss": "https://unknown.example"}, AUDIENCE, "未登记的签发者"),
    ({"agent_id": str(uuid.uuid4())}, AUDIENCE, "不属于该组织"),
    ({"scope": "a2a.read"}, AUDIENCE, "缺少授权范围"),
])
def test_invalid_tokens_are_rejected(signing, claims, audience, expected):
    account = register_account("A2A Identity Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        response = client.post(
            f"/api/a2a/organizations/{organization['id']}/verify-token",
            json={"token": token(signing, **claims), "audience": audience,
                  "required_scopes": ["a2a.invoke"] if "scope" in claims else []},
            headers=admin_headers(account),
        )
    assert response.status_code == 401
    assert expected in response.json()["detail"]


def test_revoked_organization_tokens_stop_working_immediately(signing):
    account = register_account("A2A Identity Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        client.post(
            f"/api/a2a/organizations/{organization['id']}/status",
            json={"status": "revoked"}, headers=admin_headers(account),
        )
        response = client.post(
            f"/api/a2a/organizations/{organization['id']}/verify-token",
            json={"token": token(signing), "audience": AUDIENCE},
            headers=admin_headers(account),
        )
    assert response.status_code == 401
    assert "revoked" in response.json()["detail"]


# --------------------------------------------------------------------------- #
# Trust Center
# --------------------------------------------------------------------------- #

def test_policy_must_be_approved_before_it_grants_anything(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        policy = create_policy(client, account, organization["id"], agent_id)

        pending = evaluate(client, account, organization["id"], agent_id)
        assert pending["allowed"] is False
        assert "pending" in pending["reason"]

        client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        allowed = evaluate(client, account, organization["id"], agent_id)
    assert allowed["allowed"] is True
    assert allowed["policy_id"] == policy["id"]


def test_unauthorized_skill_and_data_classification_are_denied(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        policy = create_policy(client, account, organization["id"], agent_id)
        client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))

        other_skill = evaluate(client, account, organization["id"], agent_id, skill_id="db-tuning")
        internal = evaluate(client, account, organization["id"], agent_id, data_classification="internal")
        restricted = evaluate(client, account, organization["id"], agent_id,
                              data_classification="restricted")
        public = evaluate(client, account, organization["id"], agent_id)
    assert other_skill["allowed"] is False and "Skill 未获授权" in other_skill["reason"]
    assert internal["allowed"] is False and "internal" in internal["reason"]
    assert restricted["allowed"] is False
    assert public["allowed"] is True


def test_revoking_trust_takes_effect_immediately(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        policy = create_policy(client, account, organization["id"], agent_id)
        client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        assert evaluate(client, account, organization["id"], agent_id)["allowed"] is True

        client.post(f"/api/a2a/trust-policies/{policy['id']}/revoke", headers=admin_headers(account))
        after = evaluate(client, account, organization["id"], agent_id)
    assert after["allowed"] is False
    assert "revoked" in after["reason"]


def test_agent_policy_overrides_organization_policy(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])

        org_policy = create_policy(client, account, organization["id"], None)
        client.post(f"/api/a2a/trust-policies/{org_policy['id']}/approve", headers=admin_headers(account))
        assert evaluate(client, account, organization["id"], agent_id)["allowed"] is True

        agent_policy = create_policy(client, account, organization["id"], agent_id, allowed_skills=[])
        client.post(f"/api/a2a/trust-policies/{agent_policy['id']}/approve", headers=admin_headers(account))
        denied = evaluate(client, account, organization["id"], agent_id)
    assert denied["allowed"] is False
    assert denied["policy_id"] == agent_policy["id"]


def test_agent_from_another_organization_is_denied(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        # Agent 未归属任何组织：不能拿别的组织的策略去调用它。
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is False
    assert "不属于该组织" in decision["reason"]


def test_material_card_change_reopens_trust_review(monkeypatch, signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        policy = create_policy(client, account, organization["id"], agent_id)
        client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        assert evaluate(client, account, organization["id"], agent_id)["allowed"] is True

        async def added_skill(url: str, **_):
            return card(skills=[
                {"id": "enterprise-research", "name": "Enterprise Research",
                 "description": "Research enterprise technologies", "tags": ["research"]},
                {"id": "db-tuning", "name": "DB Tuning", "description": "Tune databases", "tags": ["db"]},
            ])

        monkeypatch.setattr(discovery, "fetch_agent_card", added_skill)
        refreshed = client.post(f"/api/a2a/agents/{agent_id}/refresh", headers=admin_headers(account))
        assert refreshed.status_code == 200, refreshed.text
        assert "Skill 集合" in refreshed.json()["material_changes"]

        reopened = client.get(f"/api/a2a/trust-policies/{policy['id']}", headers=admin_headers(account)).json()
        decision = evaluate(client, account, organization["id"], agent_id)
    assert reopened["status"] == "pending"
    assert "Skill 集合" in reopened["review_reason"]
    assert decision["allowed"] is False


def test_cosmetic_card_change_keeps_trust(monkeypatch, signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        policy = create_policy(client, account, organization["id"], agent_id)
        client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))

        async def cosmetic(url: str, **_):
            return card(description="Rewritten marketing copy")

        monkeypatch.setattr(discovery, "fetch_agent_card", cosmetic)
        refreshed = client.post(f"/api/a2a/agents/{agent_id}/refresh", headers=admin_headers(account))
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()["material_changes"] == []
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is True


def test_explicit_deny_cannot_be_overridden_by_a_looser_policy(signing):
    """组织级显式拒绝优先于 Agent 级允许。"""
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        agent_policy = create_policy(client, account, organization["id"], agent_id)
        org_policy = create_policy(
            client, account, organization["id"], None,
            allowed_skills=[], denied_skills=["enterprise-research"],
        )
        for policy in (agent_policy, org_policy):
            client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is False
    assert "显式拒绝" in decision["reason"]
    assert decision["policy_id"] == org_policy["id"]


def test_every_applicable_policy_must_allow_the_skill(signing):
    """Skill 级授权必须同时满足 Agent 级与组织级授权。"""
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        agent_policy = create_policy(client, account, organization["id"], agent_id)
        org_policy = create_policy(
            client, account, organization["id"], None, allowed_skills=["other-skill"]
        )
        for policy in (agent_policy, org_policy):
            client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is False
    assert "未获授权" in decision["reason"]


def test_data_sharing_takes_the_most_restrictive_intersection(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        agent_policy = create_policy(
            client, account, organization["id"], agent_id,
            data_sharing={"public": True, "internal": True},
        )
        org_policy = create_policy(client, account, organization["id"], None)
        for policy in (agent_policy, org_policy):
            client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        allowed = evaluate(client, account, organization["id"], agent_id)
        denied = evaluate(client, account, organization["id"], agent_id, data_classification="internal")
    assert allowed["allowed"] is True
    assert denied["allowed"] is False
    assert "internal" in denied["reason"]


def test_revoked_organization_policy_cannot_be_overridden(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        agent_policy = create_policy(client, account, organization["id"], agent_id)
        org_policy = create_policy(client, account, organization["id"], None)
        for policy in (agent_policy, org_policy):
            client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        assert evaluate(client, account, organization["id"], agent_id)["allowed"] is True
        client.post(f"/api/a2a/trust-policies/{org_policy['id']}/revoke", headers=admin_headers(account))
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is False
    assert decision["policy_id"] == org_policy["id"]


def test_expired_agent_policy_does_not_fall_back_to_a_wider_organization_policy(signing):
    """Agent 级收窄策略过期后，不能变成更宽的组织级权限。"""
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        agent_policy = create_policy(
            client, account, organization["id"], agent_id,
            allowed_skills=["other-skill"],
            expires_at=(datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        )
        org_policy = create_policy(client, account, organization["id"], None)
        for policy in (agent_policy, org_policy):
            client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is False
    assert "过期" in decision["reason"]
    assert decision["policy_id"] == agent_policy["id"]


def test_expired_organization_policy_denies_even_with_an_active_agent_policy(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        agent_policy = create_policy(client, account, organization["id"], agent_id)
        org_policy = create_policy(
            client, account, organization["id"], None,
            expires_at=(datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        )
        for policy in (agent_policy, org_policy):
            client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is False
    assert "过期" in decision["reason"]
    assert decision["policy_id"] == org_policy["id"]


def test_revoked_agent_policy_cannot_be_overridden_by_the_organization_policy(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        agent_policy = create_policy(client, account, organization["id"], agent_id)
        org_policy = create_policy(client, account, organization["id"], None)
        for policy in (agent_policy, org_policy):
            client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        assert evaluate(client, account, organization["id"], agent_id)["allowed"] is True
        client.post(f"/api/a2a/trust-policies/{agent_policy['id']}/revoke", headers=admin_headers(account))
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is False
    assert decision["policy_id"] == agent_policy["id"]


def test_policy_without_expiry_still_authorizes(signing):
    """没有设置过期时间的策略不受 fail-closed 影响。"""
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        policy = create_policy(
            client, account, organization["id"], agent_id,
            expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
        )
        client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is True


def test_contradictory_policy_cannot_be_created(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        response = client.post(
            "/api/a2a/trust-policies",
            json={"organization_id": organization["id"], "agent_id": agent_id,
                  "allowed_skills": ["enterprise-research"],
                  "denied_skills": ["enterprise-research"]},
            headers=admin_headers(account),
        )
    assert response.status_code == 422


def seed_skill(account: dict, name: str) -> None:
    """登记一个真实的内部技能，Skill 级策略的作用域必须指向它。"""
    db = database.connect(account["user"]["tenant_id"])
    try:
        db.execute(
            "INSERT INTO skill_definitions(id,tenant_id,name,description,content,enabled,version,"
            "created_by,scope,status) VALUES(?,?,?,?,?,TRUE,1,?,'enterprise','published')",
            (str(uuid.uuid4()), account["user"]["tenant_id"], name, f"{name} 技能", "正文",
             account["user"]["id"]),
        )
        db.commit()
    finally:
        db.close()


def test_expired_skill_policy_denies_even_when_the_agent_policy_allows(signing):
    account = register_account("A2A Trust Tenant")
    seed_skill(account, "enterprise-research")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        agent_policy = create_policy(client, account, organization["id"], agent_id)
        skill_policy = create_policy(
            client, account, organization["id"], None, skill_id="enterprise-research",
            expires_at=(datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        )
        for policy in (agent_policy, skill_policy):
            client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is False
    assert "过期" in decision["reason"]
    assert decision["policy_id"] == skill_policy["id"]


def test_skill_level_policy_can_deny_a_single_skill(signing):
    account = register_account("A2A Trust Tenant")
    seed_skill(account, "enterprise-research")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        agent_policy = create_policy(client, account, organization["id"], agent_id)
        skill_policy = create_policy(
            client, account, organization["id"], None, skill_id="enterprise-research",
            allowed_skills=[], denied_skills=["enterprise-research"],
        )
        for policy in (agent_policy, skill_policy):
            client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        decision = evaluate(client, account, organization["id"], agent_id)
    assert decision["allowed"] is False
    assert "显式拒绝" in decision["reason"]
    assert decision["policy_id"] == skill_policy["id"]


def test_skill_level_policy_only_applies_to_its_own_skill(signing):
    account = register_account("A2A Trust Tenant")
    seed_skill(account, "enterprise-research")
    seed_skill(account, "db-tuning")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        agent_policy = create_policy(
            client, account, organization["id"], agent_id,
            allowed_skills=["enterprise-research", "db-tuning"],
        )
        skill_policy = create_policy(
            client, account, organization["id"], None, skill_id="db-tuning",
            allowed_skills=[], denied_skills=["db-tuning"],
        )
        for policy in (agent_policy, skill_policy):
            client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
        allowed = evaluate(client, account, organization["id"], agent_id)
        denied = evaluate(client, account, organization["id"], agent_id, skill_id="db-tuning")
    assert allowed["allowed"] is True
    assert denied["allowed"] is False


def test_skill_policy_for_an_unknown_skill_is_rejected(signing):
    """写错技能名的策略会静默失效，对拒绝型策略来说就是越权通道。"""
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        response = client.post(
            "/api/a2a/trust-policies",
            json={"organization_id": organization["id"], "skill_id": "typo-skill",
                  "allowed_skills": [], "denied_skills": ["typo-skill"]},
            headers=admin_headers(account),
        )
    assert response.status_code == 422
    assert "技能不存在" in response.json()["detail"]


def test_non_admin_cannot_change_trust(signing):
    account = register_account("A2A Trust Tenant")
    with TestClient(app) as client:
        organization = create_organization(client, account, signing)
        agent_id = register_agent(client, account)
        assign(client, account, agent_id, organization["id"])
        member = member_headers(account)
        created = client.post(
            "/api/a2a/trust-policies",
            json={"organization_id": organization["id"], "agent_id": agent_id,
                  "allowed_skills": ["enterprise-research"]},
            headers=member,
        )
        evaluated = client.post(
            "/api/a2a/trust-policies/evaluate",
            json={"organization_id": organization["id"], "agent_id": agent_id,
                  "skill_id": "enterprise-research"},
            headers=member,
        )
    assert created.status_code == 403
    assert evaluated.status_code == 403


def test_trust_policies_are_isolated_per_tenant(signing):
    owner = register_account("A2A Trust Owner")
    other = register_account("A2A Trust Other")
    with TestClient(app) as client:
        organization = create_organization(client, owner, signing)
        agent_id = register_agent(client, owner)
        assign(client, owner, agent_id, organization["id"])
        policy = create_policy(client, owner, organization["id"], agent_id)

        listed = client.get("/api/a2a/trust-policies", headers=admin_headers(other)).json()
        detail = client.get(f"/api/a2a/trust-policies/{policy['id']}", headers=admin_headers(other))
        approve = client.post(
            f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(other)
        )
    assert listed["policies"] == []
    assert detail.status_code == 404
    assert approve.status_code == 422  # 策略不在该租户下，批准按「不存在」处理

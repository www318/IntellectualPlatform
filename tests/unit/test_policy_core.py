from __future__ import annotations

from datetime import UTC, datetime, timedelta

from packages.policy_core import AbacRule, AclEntry, PolicyEngine, Principal, Resource

NOW = datetime(2026, 11, 29, tzinfo=UTC)


def reader(**overrides) -> Principal:
    values = dict(id="user-1", kind="user", tenant_id="tenant-1", roles=frozenset({"analyst"}))
    values.update(overrides)
    return Principal(**values)


def document(**overrides) -> Resource:
    values = dict(id="doc-1", tenant_id="tenant-1", kind="document")
    values.update(overrides)
    return Resource(**values)


def engine() -> PolicyEngine:
    engine = PolicyEngine(role_grants={"analyst": {"document:read"}})
    engine.add_relation("doc-1", "editor", "group:legal#member")
    return engine


def test_six_layers_each_can_deny():
    policy = engine()
    user = reader()
    assert policy.decide(user=user, resource=document(), action="read").allowed

    outsider = reader(id="user-2", roles=frozenset())
    assert policy.decide(user=outsider, resource=document(), action="read").reasons == ("user_permission",)

    other_tenant = reader(tenant_id="tenant-2")
    assert "tenant_scope" in policy.decide(user=other_tenant, resource=document(), action="read").reasons

    agent = Principal(id="agent-1", kind="agent", tenant_id="tenant-1", permissions=frozenset({"document:read"}))
    decision = policy.decide(user=user, resource=document(), action="write", agent=agent)
    assert "agent_permission" in decision.reasons

    tool = Principal(id="tool-1", kind="tool", tenant_id="tenant-1", permissions=frozenset({"document:read"}))
    decision = policy.decide(user=reader(roles=frozenset({"admin"})), resource=document(), action="write", tool=tool)
    assert "tool_permission" in decision.reasons


def test_model_cannot_assert_identity_it_was_not_issued():
    policy = engine()
    decision = policy.decide(user=reader(), resource=document(), action="read", context={"agent_id": "ghost"})
    assert not decision.allowed
    assert "agent_identity_unverified" in decision.reasons

    decision = policy.decide(user=reader(), resource=document(), action="read", context={"tool_id": "ghost"})
    assert "tool_identity_unverified" in decision.reasons


def test_acl_expiry_and_rebac_relations():
    policy = PolicyEngine()
    resource = document(acl=(
        AclEntry("user-expired", frozenset({"read"}), expires_at=NOW - timedelta(days=1)),
        AclEntry("user-temp", frozenset({"write"}), expires_at=NOW + timedelta(days=1)),
    ))
    assert not policy.decide(user=reader(id="user-expired"), resource=resource, action="read", now=NOW).allowed
    assert policy.decide(user=reader(id="user-temp"), resource=resource, action="write", now=NOW).allowed

    policy.add_relation("doc-1", "editor", "group:legal#member")
    member = reader(id="user-3", attributes={"groups": ["legal"]})
    assert policy.decide(user=member, resource=resource, action="update", now=NOW).allowed
    assert not policy.decide(user=member, resource=resource, action="delete", now=NOW).allowed

    owner = document(owner_id="user-4")
    assert policy.decide(user=reader(id="user-4"), resource=owner, action="delete", now=NOW).allowed


def test_side_effect_actions_return_approval_obligations_instead_of_permanent_grants():
    policy = PolicyEngine(role_grants={"admin": {"*"}})
    admin = reader(roles=frozenset({"admin"}))
    decision = policy.decide(user=admin, resource=document(), action="delete")
    assert decision.allowed
    assert "human_approval_required" in decision.obligations
    assert "execution_grant:temporary" in decision.obligations

    granted = policy.decide(user=admin, resource=document(), action="delete",
                            context={"approval_token": "grant-1"})
    assert granted.obligations == ()


def test_abac_deny_overrides_role_grant_and_runtime_channel_is_enforced():
    policy = PolicyEngine(
        role_grants={"admin": {"*"}},
        abac_rules=[AbacRule("no-contractors", effect="deny", subject_attribute="contractor", equals=True)],
        allowed_channels={"web", "feishu"},
    )
    contractor = reader(roles=frozenset({"admin"}), attributes={"contractor": True})
    assert not policy.decide(user=contractor, resource=document(), action="read").allowed

    decision = policy.decide(user=reader(roles=frozenset({"admin"})), resource=document(),
                             action="read", context={"channel": "public-api"})
    assert "runtime_channel" in decision.reasons

    risky = document(risk_level=5)
    decision = policy.decide(user=reader(roles=frozenset({"admin"})), resource=risky, action="read")
    assert "runtime_risk" in decision.reasons


def test_unknown_relation_is_rejected():
    policy = PolicyEngine()
    try:
        policy.add_relation("doc-1", "superuser", "user-1")
    except ValueError as error:
        assert "unsupported relation" in str(error)
    else:  # pragma: no cover - the call must raise
        raise AssertionError("unsupported relation was accepted")

"""B5-02/03: Team Version binding and Policy engine tests.

Verifies:
- Team Version is immutable and reproducible.
- Agent Version binding is enforced.
- Policy inheritance takes strictest constraint.
- Budget/permission checks work correctly.
"""
from __future__ import annotations

import pytest

from services.team.control_plane import (
    EffectivePolicy,
    PolicyViolation,
    check_agent_allowed,
    check_risk_level,
    check_tool_allowed,
    resolve_team_policy,
)


# ─── B5-03: Policy Engine ────────────────────────────────────────────────────

class TestPolicyResolution:
    def test_takes_strictest_numeric_constraint(self) -> None:
        """Effective policy uses min() for numeric limits."""
        policy = resolve_team_policy(
            team_policy={"max_concurrent_children": 10, "max_depth": 5},
            agent_policy={"max_concurrent_children": 4, "max_depth": 2},
        )
        assert policy.max_concurrent_children == 4
        assert policy.max_depth == 2

    def test_team_cannot_loosen_agent_limit(self) -> None:
        """Team policy with higher limit doesn't override Agent's lower limit."""
        policy = resolve_team_policy(
            team_policy={"max_children": 100},
            agent_policy={"max_children": 5},
        )
        assert policy.max_children == 5

    def test_agent_cannot_loosen_team_limit(self) -> None:
        """Agent policy with higher limit doesn't override Team's lower limit."""
        policy = resolve_team_policy(
            team_policy={"max_children": 5},
            agent_policy={"max_children": 100},
        )
        assert policy.max_children == 5

    def test_allow_list_intersection(self) -> None:
        """Allow lists are intersected."""
        policy = resolve_team_policy(
            team_policy={"allowed_tools": ["read", "write", "search"]},
            agent_policy={"allowed_tools": ["read", "search"]},
        )
        assert policy.allowed_tools == frozenset({"read", "search"})

    def test_deny_list_union(self) -> None:
        """Deny lists are unioned."""
        policy = resolve_team_policy(
            team_policy={"denied_tools": ["delete"]},
            agent_policy={"denied_tools": ["shell"]},
        )
        assert policy.denied_tools == frozenset({"delete", "shell"})

    def test_risk_ceiling_takes_lowest(self) -> None:
        """Risk ceiling takes the lowest level."""
        policy = resolve_team_policy(
            team_policy={"max_risk_level": "HIGH"},
            agent_policy={"max_risk_level": "MEDIUM"},
        )
        assert policy.max_risk_level == "MEDIUM"

    def test_require_approval_is_conservative(self) -> None:
        """require_approval defaults to True when any level requires it."""
        policy = resolve_team_policy(
            team_policy={"require_approval": False},
            agent_policy={"require_approval": True},
        )
        assert policy.require_approval is True


class TestPolicyChecks:
    def test_denied_agent_rejected(self) -> None:
        policy = EffectivePolicy(denied_agents=frozenset({"agent-1"}))
        with pytest.raises(PolicyViolation):
            check_agent_allowed(policy, "agent-1")

    def test_allowed_agent_passes(self) -> None:
        policy = EffectivePolicy(allowed_agents=frozenset({"agent-1"}))
        check_agent_allowed(policy, "agent-1")

    def test_agent_not_in_allow_list_rejected(self) -> None:
        policy = EffectivePolicy(allowed_agents=frozenset({"agent-1"}))
        with pytest.raises(PolicyViolation):
            check_agent_allowed(policy, "agent-2")

    def test_denied_tool_rejected(self) -> None:
        policy = EffectivePolicy(denied_tools=frozenset({"shell"}))
        with pytest.raises(PolicyViolation):
            check_tool_allowed(policy, "shell")

    def test_risk_above_ceiling_rejected(self) -> None:
        policy = EffectivePolicy(max_risk_level="MEDIUM")
        with pytest.raises(PolicyViolation):
            check_risk_level(policy, "CRITICAL")

    def test_risk_within_ceiling_passes(self) -> None:
        policy = EffectivePolicy(max_risk_level="HIGH")
        check_risk_level(policy, "MEDIUM")


# ─── B5-02: Version Hash Consistency ─────────────────────────────────────────

class TestVersionHash:
    def test_same_members_same_hash(self) -> None:
        from services.team.control_plane.models import TeamMemberBinding, TeamPolicy, TeamVersion

        members = [
            TeamMemberBinding(agent_id="a1", agent_version_id="v1", execution_order=0),
            TeamMemberBinding(agent_id="a2", agent_version_id="v2", execution_order=1),
        ]
        policy = TeamPolicy()
        v1 = TeamVersion.create(tenant_id="t1", team_id="team1", version_number=1, members=members, policy=policy)
        v2 = TeamVersion.create(tenant_id="t1", team_id="team1", version_number=1, members=members, policy=policy)
        assert v1.config_hash == v2.config_hash

    def test_different_agent_version_different_hash(self) -> None:
        from services.team.control_plane.models import TeamMemberBinding, TeamPolicy, TeamVersion

        policy = TeamPolicy()
        v1 = TeamVersion.create(
            tenant_id="t1", team_id="team1", version_number=1,
            members=[TeamMemberBinding(agent_id="a1", agent_version_id="v1")],
            policy=policy,
        )
        v2 = TeamVersion.create(
            tenant_id="t1", team_id="team1", version_number=2,
            members=[TeamMemberBinding(agent_id="a1", agent_version_id="v2")],
            policy=policy,
        )
        assert v1.config_hash != v2.config_hash

    def test_version_is_frozen(self) -> None:
        from services.team.control_plane.models import TeamMemberBinding, TeamPolicy, TeamVersion

        version = TeamVersion.create(
            tenant_id="t1", team_id="team1", version_number=1,
            members=[TeamMemberBinding(agent_id="a1", agent_version_id="v1")],
            policy=TeamPolicy(),
        )
        with pytest.raises(AttributeError):
            version.version_number = 999

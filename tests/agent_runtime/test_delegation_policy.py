"""Delegation policy: effective limits, allowlists, risk, recursion.

Policy is what a delegation is *allowed* to do, and the tests here are about the
rule that matters most in a multi-Agent system: **a child cannot raise its own
ceiling**. Every scalar takes the strictest of parent and child.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from services.agent_runtime.delegation_errors import DelegationDenied
from services.agent_runtime.delegation_policy import (
    DelegationPolicy,
    risk_rank,
    validate_target,
)


# --------------------------------------------------------------------------
# Inheritance
# --------------------------------------------------------------------------

def test_a_child_cannot_widen_depth_beyond_its_parent() -> None:
    parent = DelegationPolicy(max_depth=3)
    child = DelegationPolicy(max_depth=5)
    assert child.inherit(parent).max_depth == 3


def test_a_child_may_narrow_depth() -> None:
    parent = DelegationPolicy(max_depth=3)
    child = DelegationPolicy(max_depth=1)
    assert child.inherit(parent).max_depth == 1


def test_token_budget_takes_the_minimum() -> None:
    parent = DelegationPolicy(max_token_budget=100_000)
    child = DelegationPolicy(max_token_budget=50_000)
    assert child.inherit(parent).max_token_budget == 50_000
    assert parent.inherit(child).max_token_budget == 50_000


def test_cost_budget_takes_the_minimum() -> None:
    parent = DelegationPolicy(max_cost_budget_usd=Decimal("2.00"))
    child = DelegationPolicy(max_cost_budget_usd=Decimal("5.00"))
    assert child.inherit(parent).max_cost_budget_usd == Decimal("2.00")


def test_an_absent_budget_is_unlimited_but_does_not_widen_a_real_one() -> None:
    parent = DelegationPolicy(max_token_budget=100_000)
    child = DelegationPolicy(max_token_budget=None)
    assert child.inherit(parent).max_token_budget == 100_000


def test_concurrency_takes_the_minimum() -> None:
    parent = DelegationPolicy(max_concurrent_children=3)
    child = DelegationPolicy(max_concurrent_children=10)
    assert child.inherit(parent).max_concurrent_children == 3


def test_risk_ceiling_takes_the_lower_risk() -> None:
    parent = DelegationPolicy(child_risk_ceiling="LOW")
    child = DelegationPolicy(child_risk_ceiling="HIGH")
    assert child.inherit(parent).child_risk_ceiling == "LOW"
    assert parent.inherit(child).child_risk_ceiling == "LOW"


def test_child_risk_ceiling_is_never_above_medium() -> None:
    assert DelegationPolicy(child_risk_ceiling="CRITICAL").child_risk_ceiling_rank() == risk_rank("MEDIUM")
    assert DelegationPolicy(child_risk_ceiling="CRITICAL").child_risk_ceiling_label() == "MEDIUM"
    assert DelegationPolicy(child_risk_ceiling="LOW").child_risk_ceiling_label() == "LOW"


def test_allowlist_is_an_intersection() -> None:
    parent = DelegationPolicy(allowed_agent_ids=frozenset({"a", "b", "c"}))
    child = DelegationPolicy(allowed_agent_ids=frozenset({"b", "c", "d"}))
    effective = child.inherit(parent).allowed_agent_ids
    assert effective == frozenset({"b", "c"})


def test_an_absent_allowlist_does_not_widen_a_parent_allowlist() -> None:
    parent = DelegationPolicy(allowed_agent_ids=frozenset({"a"}))
    child = DelegationPolicy(allowed_agent_ids=None)
    assert child.inherit(parent).allowed_agent_ids == frozenset({"a"})


def test_denylist_is_a_union() -> None:
    parent = DelegationPolicy(denied_agent_ids=frozenset({"bad"}))
    child = DelegationPolicy(denied_agent_ids=frozenset({"worse"}))
    assert child.inherit(parent).denied_agent_ids == frozenset({"bad", "worse"})


def test_recursion_requires_both_sides_to_allow_it() -> None:
    parent = DelegationPolicy(allow_recursive_delegation=False)
    child = DelegationPolicy(allow_recursive_delegation=True)
    assert child.inherit(parent).allow_recursive_delegation is False
    assert parent.inherit(child).allow_recursive_delegation is False


def test_execution_time_takes_the_minimum() -> None:
    parent = DelegationPolicy(max_execution_seconds=600)
    child = DelegationPolicy(max_execution_seconds=3600)
    assert child.inherit(parent).max_execution_seconds == 600


# --------------------------------------------------------------------------
# Target validation
# --------------------------------------------------------------------------

PARENT_ROOT = {"parent_run_id": None, "delegation_depth": 0}
PARENT_CHILD = {"parent_run_id": "run-parent", "delegation_depth": 1}


def test_target_must_not_be_the_parent_itself() -> None:
    with pytest.raises(DelegationDenied):
        validate_target(
            DelegationPolicy(),
            parent_run=PARENT_ROOT,
            target_agent_id="agent-a",
            parent_agent_id="agent-a",
        )


def test_denied_agent_is_refused() -> None:
    policy = DelegationPolicy(denied_agent_ids=frozenset({"agent-x"}))
    with pytest.raises(DelegationDenied):
        validate_target(
            policy,
            parent_run=PARENT_ROOT,
            target_agent_id="agent-x",
            parent_agent_id="parent",
        )


def test_agent_outside_the_allowlist_is_refused() -> None:
    policy = DelegationPolicy(allowed_agent_ids=frozenset({"agent-a"}))
    with pytest.raises(DelegationDenied):
        validate_target(
            policy,
            parent_run=PARENT_ROOT,
            target_agent_id="agent-b",
            parent_agent_id="parent",
        )


def test_agent_inside_the_allowlist_is_accepted() -> None:
    policy = DelegationPolicy(allowed_agent_ids=frozenset({"agent-a"}))
    validate_target(
        policy,
        parent_run=PARENT_ROOT,
        target_agent_id="agent-a",
        parent_agent_id="parent",
    )


def test_recursion_is_refused_when_disabled() -> None:
    policy = DelegationPolicy(allow_recursive_delegation=False)
    with pytest.raises(DelegationDenied):
        validate_target(
            policy,
            parent_run=PARENT_CHILD,
            target_agent_id="agent-a",
            parent_agent_id="parent",
        )
    # A root may still delegate its first level.
    validate_target(
        policy,
        parent_run=PARENT_ROOT,
        target_agent_id="agent-a",
        parent_agent_id="parent",
    )


def test_depth_ceiling_is_enforced() -> None:
    policy = DelegationPolicy(max_depth=2)
    validate_target(
        policy,
        parent_run={"parent_run_id": "p", "delegation_depth": 1},
        target_agent_id="agent-a",
        parent_agent_id="parent",
    )
    with pytest.raises(DelegationDenied):
        validate_target(
            policy,
            parent_run={"parent_run_id": "p", "delegation_depth": 2},
            target_agent_id="agent-a",
            parent_agent_id="parent",
        )


def test_risk_above_the_ceiling_is_refused() -> None:
    policy = DelegationPolicy(child_risk_ceiling="LOW")
    with pytest.raises(DelegationDenied):
        validate_target(
            policy,
            parent_run=PARENT_ROOT,
            target_agent_id="agent-a",
            parent_agent_id="parent",
            target_risk_level="HIGH",
        )


def test_team_membership_is_required_when_configured() -> None:
    policy = DelegationPolicy(allowed_team_ids=frozenset({"team-dev"}))
    with pytest.raises(DelegationDenied):
        validate_target(
            policy,
            parent_run=PARENT_ROOT,
            target_agent_id="agent-a",
            parent_agent_id="parent",
            target_team_ids=["team-other"],
        )
    validate_target(
        policy,
        parent_run=PARENT_ROOT,
        target_agent_id="agent-a",
        parent_agent_id="parent",
        target_team_ids=["team-dev"],
    )

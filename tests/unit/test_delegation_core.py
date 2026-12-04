"""Pure-logic tests for the delegation core.

Everything here is a pure function or a frozen dataclass, so none of it needs
PostgreSQL. The database-backed paths (child run creation, budget counts) are
covered by ``tests/test_delegation.py`` against a live test database.
"""

from __future__ import annotations

import pytest

from services.agent_runtime.delegation import (
    DEFAULT_MAX_CHILDREN,
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_TOTAL_RUNS,
    MAX_DELEGATION_DEPTH,
    DelegateStep,
    DelegateStepError,
    DelegationDenied,
    DelegationLimitExceeded,
    DelegationPolicy,
    check_budget,
    child_tool_policy,
    resolve_target,
)


# --------------------------------------------------------------------------
# DelegateStep
# --------------------------------------------------------------------------

def test_delegate_step_parses_a_complete_call() -> None:
    step = DelegateStep.from_arguments("step1", {
        "target_agent_id": "agent-research",
        "task": "分析现有 Harness 架构并输出结构化报告",
        "depends_on": ["step0"],
        "input_refs": ["step0.summary"],
        "expected_output": {"required": ["summary", "findings"]},
        "constraints": ["不得修改认证模块", "不得自动提交 Git"],
        "timeout_seconds": "300",
        "max_retries": 2,
    })
    assert step.id == "step1"
    assert step.target_agent_id == "agent-research"
    assert step.depends_on == ("step0",)
    assert step.input_refs == ("step0.summary",)
    assert step.expected_output["required"] == ["summary", "findings"]
    assert step.constraints == ("不得修改认证模块", "不得自动提交 Git")
    assert step.timeout_seconds == 300.0
    assert step.max_retries == 2


def test_delegate_step_rejects_a_missing_target() -> None:
    with pytest.raises(DelegateStepError):
        DelegateStep.from_arguments("step1", {"task": "do something"})


def test_delegate_step_rejects_a_missing_task() -> None:
    with pytest.raises(DelegateStepError):
        DelegateStep.from_arguments("step1", {"target_agent_id": "agent-a"})


def test_delegate_step_rejects_an_oversized_task() -> None:
    with pytest.raises(DelegateStepError):
        DelegateStep.from_arguments("step1", {
            "target_agent_id": "agent-a",
            "task": "x" * 8001,
        })


def test_delegate_step_rejects_a_non_object_expected_output() -> None:
    with pytest.raises(DelegateStepError):
        DelegateStep.from_arguments("step1", {
            "target_agent_id": "agent-a",
            "task": "do it",
            "expected_output": ["not", "an", "object"],
        })


def test_delegate_step_falls_back_to_defaults_for_bad_numbers() -> None:
    step = DelegateStep.from_arguments("step1", {
        "target_agent_id": "agent-a",
        "task": "do it",
        "timeout_seconds": -5,
        "max_retries": "not-a-number",
        "child_sequence": -1,
    })
    assert step.timeout_seconds > 0
    assert step.max_retries == 1
    assert step.child_sequence == 0


def test_delegate_step_accepts_a_scalar_constraint() -> None:
    step = DelegateStep.from_arguments("step1", {
        "target_agent_id": "agent-a",
        "task": "do it",
        "constraints": "只读",
    })
    assert step.constraints == ("只读",)


# --------------------------------------------------------------------------
# DelegationPolicy
# --------------------------------------------------------------------------

def test_policy_defaults_are_bounded() -> None:
    policy = DelegationPolicy().clamp(env_depth=MAX_DELEGATION_DEPTH)
    assert policy.max_depth == DEFAULT_MAX_DEPTH
    assert policy.max_children == DEFAULT_MAX_CHILDREN
    assert policy.max_total_runs == DEFAULT_MAX_TOTAL_RUNS
    assert policy.child_risk_ceiling() == "MEDIUM"


def test_policy_clamp_respects_the_process_ceiling() -> None:
    # A stored policy cannot ask for more depth than the process allows.
    policy = DelegationPolicy(max_depth=4).clamp(env_depth=2)
    assert policy.max_depth == 2
    # And never more than the schema can hold.
    assert DelegationPolicy(max_depth=99).clamp(env_depth=99).max_depth == MAX_DELEGATION_DEPTH


def test_policy_clamp_never_returns_a_depth_below_one() -> None:
    assert DelegationPolicy(max_depth=0).clamp(env_depth=0).max_depth == 1


def test_policy_child_risk_ceiling_is_clamped_to_medium() -> None:
    # Even a permissive stored policy cannot push a child past MEDIUM. The
    # accessor returns the *effective* ceiling so no caller can get it wrong.
    assert DelegationPolicy(max_child_risk_level="CRITICAL").child_risk_ceiling() == "MEDIUM"
    assert DelegationPolicy(max_child_risk_level="HIGH").child_risk_ceiling() == "MEDIUM"
    assert DelegationPolicy(max_child_risk_level="LOW").child_risk_ceiling() == "LOW"
    assert DelegationPolicy(max_child_risk_level="MEDIUM").child_risk_ceiling() == "MEDIUM"
    assert DelegationPolicy(max_child_risk_level="garbage").child_risk_ceiling() == "MEDIUM"


def test_policy_allowlist_allows_anything_when_unset() -> None:
    policy = DelegationPolicy()
    assert policy.may_target("agent-a") is True
    assert policy.may_target("agent-b") is True


def test_policy_allowlist_restricts_targets_when_set() -> None:
    policy = DelegationPolicy(allowed_target_agent_ids=frozenset({"agent-a"}))
    assert policy.may_target("agent-a") is True
    assert policy.may_target("agent-b") is False


def test_policy_denylist_wins_over_allowlist() -> None:
    policy = DelegationPolicy(
        allowed_target_agent_ids=frozenset({"agent-a", "agent-b"}),
        deny_target_agent_ids=frozenset({"agent-b"}),
    )
    assert policy.may_target("agent-a") is True
    assert policy.may_target("agent-b") is False


# --------------------------------------------------------------------------
# Target resolution
# --------------------------------------------------------------------------

class _FakeCursor:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeDb:
    """Just enough of a DB cursor to exercise ``resolve_target``'s guards."""

    def __init__(self, row):
        self._row = row
        self.statements: list[tuple[str, tuple]] = []

    def execute(self, statement, params=()):
        self.statements.append((statement, tuple(params)))
        return _FakeCursor(self._row)


def test_resolve_target_rejects_an_empty_target() -> None:
    with pytest.raises(DelegationDenied):
        resolve_target(
            _FakeDb(None),
            tenant_id="t", parent_agent_id="parent", target_agent_id="",
            policy=DelegationPolicy(),
        )


def test_resolve_target_rejects_self_delegation() -> None:
    with pytest.raises(DelegationDenied):
        resolve_target(
            _FakeDb(None),
            tenant_id="t", parent_agent_id="parent", target_agent_id="parent",
            policy=DelegationPolicy(),
        )


def test_resolve_target_rejects_a_target_outside_the_allowlist() -> None:
    policy = DelegationPolicy(allowed_target_agent_ids=frozenset({"agent-a"}))
    with pytest.raises(DelegationDenied):
        resolve_target(
            _FakeDb(None),
            tenant_id="t", parent_agent_id="parent", target_agent_id="agent-b",
            policy=policy,
        )


def test_resolve_target_rejects_an_unknown_target() -> None:
    with pytest.raises(DelegationDenied):
        resolve_target(
            _FakeDb(None),
            tenant_id="t", parent_agent_id="parent", target_agent_id="agent-x",
            policy=DelegationPolicy(),
        )


def test_resolve_target_rejects_an_inactive_target() -> None:
    row = {"id": "agent-a", "name": "A", "status": "disabled", "description": ""}
    with pytest.raises(DelegationDenied):
        resolve_target(
            _FakeDb(row),
            tenant_id="t", parent_agent_id="parent", target_agent_id="agent-a",
            policy=DelegationPolicy(),
        )


def test_resolve_target_accepts_an_active_target() -> None:
    row = {"id": "agent-a", "name": "A", "status": "active", "description": ""}
    resolved = resolve_target(
        _FakeDb(row),
        tenant_id="t", parent_agent_id="parent", target_agent_id="agent-a",
        policy=DelegationPolicy(),
    )
    assert resolved["id"] == "agent-a"


# --------------------------------------------------------------------------
# Budget
# --------------------------------------------------------------------------

def test_budget_rejects_a_depth_beyond_the_policy() -> None:
    with pytest.raises(DelegationLimitExceeded):
        check_budget(
            _FakeDb({"total": 1}),
            tenant_id="t", root_run_id="root",
            policy=DelegationPolicy(max_depth=1),
            parent_depth=1, child_sequence=0,
        )


def test_budget_rejects_too_many_children() -> None:
    with pytest.raises(DelegationLimitExceeded):
        check_budget(
            _FakeDb({"total": 2}),
            tenant_id="t", root_run_id="root",
            policy=DelegationPolicy(max_children=2),
            parent_depth=0, child_sequence=2,
        )


def test_budget_rejects_a_tree_over_the_run_budget() -> None:
    with pytest.raises(DelegationLimitExceeded):
        check_budget(
            _FakeDb({"total": 20}),
            tenant_id="t", root_run_id="root",
            policy=DelegationPolicy(max_total_runs=20),
            parent_depth=0, child_sequence=0,
        )


def test_budget_accepts_a_step_inside_every_limit() -> None:
    check_budget(
        _FakeDb({"total": 2}),
        tenant_id="t", root_run_id="root",
        policy=DelegationPolicy(max_depth=2, max_children=4, max_total_runs=10),
        parent_depth=0, child_sequence=1,
    )


# --------------------------------------------------------------------------
# Child tool policy
# --------------------------------------------------------------------------

def test_child_tool_policy_never_inherits_the_parent_allowlist() -> None:
    policy = child_tool_policy(DelegationPolicy())
    assert policy["allowed_tools"] == []
    assert policy["exclude_approval_required"] is True


def test_child_tool_policy_always_excludes_ask_user() -> None:
    policy = child_tool_policy(DelegationPolicy())
    assert "ask_user" in policy["disallowed_tools"]


def test_child_tool_policy_caps_risk_at_medium() -> None:
    permissive = DelegationPolicy(max_child_risk_level="CRITICAL")
    assert child_tool_policy(permissive)["max_risk_level"] in {"LOW", "MEDIUM"}

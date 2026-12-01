"""Sub-run tool pool: global bans, sandbox clamp and the Agent allowlist."""
from __future__ import annotations

from services.agent_runtime.tool_policy import (
    SUBRUN_DISALLOWED_TOOLS,
    apply_sandbox,
    filter_tools,
    normalize_policy,
)


def _tools() -> list[dict]:
    return [
        {"name": "ask_user", "risk_level": "LOW", "requires_approval": False},
        {"name": "policy_lookup", "risk_level": "LOW", "requires_approval": False},
        {"name": "policy_publish", "risk_level": "HIGH", "requires_approval": True},
    ]


def test_disallowed_tools_are_removed_without_touching_the_rest():
    assert [tool["name"] for tool in filter_tools(_tools())] == [
        "ask_user", "policy_lookup", "policy_publish",
    ]
    assert [
        tool["name"] for tool in filter_tools(_tools(), disallowed_tools=["ask_user"])
    ] == ["policy_lookup", "policy_publish"]


def test_restricted_sandbox_clamps_risk_and_returns_subrun_bans():
    policy = normalize_policy([], "CRITICAL", False)
    restricted = apply_sandbox(policy, "restricted")
    assert restricted["max_risk_level"] == "MEDIUM"
    assert restricted["exclude_approval_required"] is True
    assert restricted["disallowed_tools"] == sorted(SUBRUN_DISALLOWED_TOOLS)

    kept = filter_tools(
        _tools(),
        restricted["allowed_tools"],
        restricted["max_risk_level"],
        restricted["exclude_approval_required"],
        restricted["disallowed_tools"],
    )
    assert [tool["name"] for tool in kept] == ["policy_lookup"]


def test_standard_sandbox_keeps_the_question_tool_available():
    policy = apply_sandbox(normalize_policy([], "CRITICAL", False), "standard")
    assert "disallowed_tools" not in policy
    kept = filter_tools(
        _tools(),
        policy["allowed_tools"],
        policy["max_risk_level"],
        policy["exclude_approval_required"],
        policy.get("disallowed_tools"),
    )
    assert [tool["name"] for tool in kept] == ["ask_user", "policy_lookup", "policy_publish"]

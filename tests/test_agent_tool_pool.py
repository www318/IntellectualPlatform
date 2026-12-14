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


def test_worktree_scoped_writes_bypass_the_restricted_ceiling_only_for_named_tools():
    tools = _tools() + [
        {"name": "local_write_file", "risk_level": "HIGH", "requires_approval": False},
        {"name": "computer_click", "risk_level": "HIGH", "requires_approval": True},
    ]
    restricted = apply_sandbox(normalize_policy([], "CRITICAL", False), "restricted")

    baseline = filter_tools(
        tools,
        restricted["allowed_tools"],
        restricted["max_risk_level"],
        restricted["exclude_approval_required"],
        restricted["disallowed_tools"],
    )
    assert [tool["name"] for tool in baseline] == ["policy_lookup"]

    scoped = filter_tools(
        tools,
        restricted["allowed_tools"],
        restricted["max_risk_level"],
        restricted["exclude_approval_required"],
        restricted["disallowed_tools"],
        allow_high_risk_names={"local_write_file"},
    )
    assert [tool["name"] for tool in scoped] == ["policy_lookup", "local_write_file"]


def test_worktree_scoped_browser_qa_sees_the_approval_gated_task_creator(monkeypatch):
    from services.agent_runtime.run import setup as run_setup

    tools = [
        {"name": "policy_lookup", "risk_level": "LOW", "requires_approval": False},
        {"name": "browser_task_create", "risk_level": "MEDIUM", "requires_approval": True},
        {"name": "browser_task_approve", "risk_level": "MEDIUM", "requires_approval": True},
    ]
    restricted = apply_sandbox(normalize_policy([], "CRITICAL", False), "restricted")
    monkeypatch.setattr(run_setup, "load_bound_tools", lambda *args: tools)
    monkeypatch.setattr(
        run_setup, "_available_device_tools", lambda db, tenant_id, bound: bound
    )

    def names(worktree_scoped: bool) -> list[str]:
        visible = run_setup.resolve_tools(
            None,
            tenant_id="tenant",
            agent_id="agent",
            question="浏览器回归验收 c1",
            mode="auto",
            policy=restricted,
            disallowed_tools=tuple(restricted.get("disallowed_tools") or ()),
            knowledge_enabled=False,
            external_harness=False,
            text_only=False,
            coding_request=False,
            worktree_scoped=worktree_scoped,
        )
        return [tool["name"] for tool in visible]

    assert names(False) == ["policy_lookup"]
    assert names(True) == ["policy_lookup", "browser_task_create"]

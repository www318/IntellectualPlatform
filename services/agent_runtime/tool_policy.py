"""Tool policy shared by scheduled runs and the Agent executor.

Three layers are applied in order:

1. sub-run bans — a delegated child must never park its parent on a question;
2. the run sandbox — risk ceiling and approval-required tools;
3. the Agent's own allowlist — the tools bound to that Agent definition.
"""
from __future__ import annotations

import json
from typing import Iterable

RISK_ORDER = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
DEFAULT_MAX_RISK = "CRITICAL"
#: A restricted child run may never exceed this ceiling, whatever the stored
#: policy says. Delegation must not become a way to inherit privileges.
SANDBOX_MAX_RISK = "MEDIUM"
#: Tools a delegated child never sees. ``ask_user`` pauses the run until a
#: human answers; a child has no human attached, so the parent delegation would
#: only record ``blocked``. Clarification has to come from the parent Agent.
SUBRUN_DISALLOWED_TOOLS = frozenset({"ask_user"})


def normalize_policy(allowed_tools, max_risk_level: str | None, exclude_approval_required: bool = False) -> dict:
    level = (max_risk_level or DEFAULT_MAX_RISK).strip().upper()
    if level not in RISK_ORDER:
        raise ValueError(f"unknown risk level: {max_risk_level}")
    if isinstance(allowed_tools, str):
        try:
            allowed_tools = json.loads(allowed_tools)
        except ValueError:
            allowed_tools = []
    if not isinstance(allowed_tools, (list, tuple, set)):
        allowed_tools = []
    names = [str(name).strip() for name in allowed_tools if str(name).strip()]
    return {
        "allowed_tools": sorted(set(names)),
        "max_risk_level": level,
        "exclude_approval_required": bool(exclude_approval_required),
    }


def filter_tools(
    tools: list[dict],
    allowed_tools: list[str] | None = None,
    max_risk_level: str = DEFAULT_MAX_RISK,
    exclude_approval_required: bool = False,
    disallowed_tools: Iterable[str] | None = None,
) -> list[dict]:
    """Keep tools inside the risk ceiling, allowlist, sandbox and sub-run bans.

    Unknown risk levels are treated as above every ceiling, so a malformed tool
    definition cannot slip through a LOW/MEDIUM schedule.
    """
    policy = normalize_policy(allowed_tools, max_risk_level, exclude_approval_required)
    ceiling = RISK_ORDER[policy["max_risk_level"]]
    allowed = set(policy["allowed_tools"])
    banned = {str(name).strip() for name in (disallowed_tools or ()) if str(name).strip()}
    return [
        tool
        for tool in tools
        if RISK_ORDER.get(str(tool.get("risk_level") or "").upper(), 99) <= ceiling
        and (not allowed or tool.get("name") in allowed)
        and not (policy["exclude_approval_required"] and tool.get("requires_approval"))
        and tool.get("name") not in banned
    ]


def apply_sandbox(policy: dict, sandbox_profile: str | None) -> dict:
    """Clamp a normalized policy to the sandbox profile of the run.

    A ``restricted`` run is the only profile used by delegated child runs: it
    is capped at MEDIUM risk and refuses every tool that needs a human
    approval. Applying it at execution time (not only when the row is created)
    means a crafted or stale ``allowed_tools``/``max_risk_level`` value cannot
    escalate a child run.
    """
    if (sandbox_profile or "standard").strip().lower() != "restricted":
        return policy
    ceiling = RISK_ORDER[SANDBOX_MAX_RISK]
    clamped = policy["max_risk_level"]
    if RISK_ORDER.get(clamped, 99) > ceiling:
        clamped = SANDBOX_MAX_RISK
    return {
        **policy,
        "max_risk_level": clamped,
        "exclude_approval_required": True,
        "disallowed_tools": sorted(SUBRUN_DISALLOWED_TOOLS),
    }


def validate_allowlist(allowed_tools: list[str] | None, bound_tool_names: set[str]) -> None:
    unknown = {name for name in (allowed_tools or []) if name not in bound_tool_names}
    if unknown:
        raise ValueError(f"tools are not bound to this Agent: {', '.join(sorted(unknown))}")

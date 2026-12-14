"""Tool policy shared by scheduled runs, the Agent executor and the orchestrator.

This module owns two related but separate concerns:

* **Capability policy** (``normalize_policy`` / ``filter_tools`` /
  ``apply_sandbox`` / ``validate_allowlist``) decides *which* tools a run may
  see. Three layers are applied in order:

  1. sub-run bans — a delegated child must never park its parent on a question;
  2. the run sandbox — risk ceiling and approval-required tools;
  3. the Agent's own allowlist — the tools bound to that Agent definition.

* **Execution semantics** (``ToolPolicy`` / ``policy_for`` /
  ``ResourceScheduler``) decides *how* one admitted call is executed.
  Host-owned: model arguments never grant retry privileges. Unknown tools use
  an exclusive barrier and are not automatically replayed. Resource
  arbitration is scoped to one plan; device runtimes additionally own their
  native desktop lock, which is not a distributed filesystem lock.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Iterable

# ---------------------------------------------------------------------------
# Execution semantics
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ToolPolicy:
    read_only: bool = False
    retry_safe: bool = False
    resources: tuple[str, ...] = ("*",)


_READS = frozenset({
    "local_read_file", "local_list_dir", "local_search_files",
    "computer_list_windows", "computer_ui_tree",
    "knowledge_search", "compare_versions", "web_search", "web_fetch",
})
_FILE_WRITES = frozenset({"local_write_file", "local_apply_patch"})
_BROWSER_READS = frozenset({"web_browser_fetch", "web_browser_extract"})
_BROWSER_TOOLS = frozenset({
    "web_browser_fetch", "web_browser_extract", "web_browser_navigate", "web_browser_interact",
})


def policy_for(tool: str, arguments: dict) -> ToolPolicy:
    """Conservative built-in registry, independent of LLM supplied metadata."""
    if tool in _BROWSER_TOOLS:
        # 浏览器会话是有状态资源：写操作不能与其他浏览器步骤并行。
        return ToolPolicy(tool in _BROWSER_READS, tool in _BROWSER_READS, ("browser",))
    if tool.startswith("computer_"):
        return ToolPolicy(tool in _READS, tool in _READS, ("desktop",))
    if tool in {"local_read_file", *_FILE_WRITES}:
        # Symlink aliases are not known to the server, so all local files
        # share a workspace resource instead of trusting path strings.
        return ToolPolicy(tool in _READS, tool in _READS, ("workspace",))
    if tool in {"local_list_dir", "local_search_files"}:
        return ToolPolicy(True, True, ("workspace",))
    if tool in _READS:
        return ToolPolicy(True, True, ("retrieval",))
    return ToolPolicy()


class ResourceScheduler:
    """Bounded reader/writer admission with FIFO ordering for conflicts."""

    def __init__(self, max_parallel: int = 8):
        if max_parallel < 1:
            raise ValueError("max_parallel must be positive")
        self.max_parallel = max_parallel
        self.condition = asyncio.Condition()
        self.active: dict[object, ToolPolicy] = {}
        self.waiting: dict[object, ToolPolicy] = {}

    @staticmethod
    def conflicts(left: ToolPolicy, right: ToolPolicy) -> bool:
        if left.read_only and right.read_only:
            return False
        return ("*" in left.resources or "*" in right.resources
                or bool(set(left.resources) & set(right.resources)))

    def ready(self, ticket: object, policy: ToolPolicy) -> bool:
        if len(self.active) >= self.max_parallel:
            return False
        if any(self.conflicts(policy, other) for other in self.active.values()):
            return False
        for queued, other in self.waiting.items():
            if queued is ticket:
                return True
            if self.conflicts(policy, other):
                return False
        return False

    @asynccontextmanager
    async def acquire(self, policy: ToolPolicy):
        ticket = object()
        async with self.condition:
            self.waiting[ticket] = policy
            try:
                await self.condition.wait_for(lambda: self.ready(ticket, policy))
                self.active[ticket] = policy
            finally:
                self.waiting.pop(ticket, None)
                self.condition.notify_all()
        try:
            yield
        finally:
            async with self.condition:
                self.active.pop(ticket, None)
                self.condition.notify_all()


# ---------------------------------------------------------------------------
# Capability policy
# ---------------------------------------------------------------------------

RISK_ORDER = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
DEFAULT_MAX_RISK = "CRITICAL"
#: A restricted child run may never exceed this ceiling, whatever the stored
#: policy says. Delegation must not become a way to inherit privileges.
SANDBOX_MAX_RISK = "MEDIUM"
#: Tools a delegated child never sees. ``ask_user`` pauses the run until a
#: human answers; a child has no human attached, so the parent delegation would
#: only record ``blocked``. Clarification has to come from the parent Agent.
SUBRUN_DISALLOWED_TOOLS = frozenset({"ask_user"})

#: Worktree-scoped Browser QA needs ``browser_task_create``. It is a MEDIUM
#: tool whose binding requires approval, so restricted sub-runs used by the
#: Browser QA Fix Loop otherwise cannot see it at all. This only keeps the
#: tool visible; the normal approval gate still decides whether it may run.
WORKTREE_APPROVAL_TOOL_NAMES = frozenset({"browser_task_create"})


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
    allow_high_risk_names: Iterable[str] | None = None,
    allow_approval_required_names: Iterable[str] | None = None,
) -> list[dict]:
    """Keep tools inside the risk ceiling, allowlist, sandbox and sub-run bans.

    Unknown risk levels are treated as above every ceiling, so a malformed tool
    definition cannot slip through a LOW/MEDIUM schedule.

    ``allow_high_risk_names`` is only for Worktree-scoped file tools: those
    writes are authorized by the server-owned Files Scope and audited per
    operation, so they may exceed the delegated MEDIUM ceiling while every
    other HIGH tool (shell, computer control, browser interaction) stays out.
    ``allow_approval_required_names`` only lifts the restricted *visibility*
    filter for the named tools; those calls still go through the approval
    gate and are never auto-approved here.
    """
    policy = normalize_policy(allowed_tools, max_risk_level, exclude_approval_required)
    ceiling = RISK_ORDER[policy["max_risk_level"]]
    allowed = set(policy["allowed_tools"])
    banned = {str(name).strip() for name in (disallowed_tools or ()) if str(name).strip()}
    elevated = {str(name).strip() for name in (allow_high_risk_names or ()) if str(name).strip()}
    approval_exempt = {
        str(name).strip() for name in (allow_approval_required_names or ()) if str(name).strip()
    }
    return [
        tool
        for tool in tools
        if (
            tool.get("name") in elevated
            or tool.get("name") in approval_exempt
            or (
                RISK_ORDER.get(str(tool.get("risk_level") or "").upper(), 99) <= ceiling
                and not (policy["exclude_approval_required"] and tool.get("requires_approval"))
            )
        )
        and (not allowed or tool.get("name") in allowed)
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

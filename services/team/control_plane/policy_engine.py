"""Team Policy resolution engine.

Resolves effective policy by taking the strictest constraint at each level:
Platform → Tenant → Team → Agent. Child levels cannot expand parent authorization.

For numeric limits: effective = min(all levels)
For allow-lists: intersection
For deny-lists: union
For risk ceiling: lowest
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("ipx.team.policy_engine")

RISK_LEVELS = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


class PolicyViolation(Exception):
    """The requested action violates the effective policy."""


@dataclass(frozen=True)
class EffectivePolicy:
    """The resolved policy after merging all levels."""

    max_children: int = 10
    max_concurrent_children: int = 4
    max_total_runs: int = 20
    max_depth: int = 3
    max_token_budget: int = 500_000
    max_cost_budget_usd: float = 50.0
    max_execution_seconds: int = 3600
    allowed_agents: frozenset[str] = frozenset()
    denied_agents: frozenset[str] = frozenset()
    allowed_tools: frozenset[str] = frozenset()
    denied_tools: frozenset[str] = frozenset()
    max_risk_level: str = "MEDIUM"
    require_approval: bool = True

    def may_use_agent(self, agent_id: str) -> bool:
        if agent_id in self.denied_agents:
            return False
        if self.allowed_agents and agent_id not in self.allowed_agents:
            return False
        return True

    def may_use_tool(self, tool_name: str) -> bool:
        if tool_name in self.denied_tools:
            return False
        if self.allowed_tools and tool_name not in self.allowed_tools:
            return False
        return True

    def risk_within_ceiling(self, risk_level: str) -> bool:
        return RISK_LEVELS.get(risk_level, 0) <= RISK_LEVELS.get(self.max_risk_level, 2)


def resolve_team_policy(
    *,
    team_policy: dict[str, Any] | None = None,
    agent_policy: dict[str, Any] | None = None,
    platform_limits: dict[str, Any] | None = None,
) -> EffectivePolicy:
    """Resolve effective policy from all levels.

    Each level can only make the policy stricter, never looser.
    """
    levels = [p for p in (platform_limits, team_policy, agent_policy) if p]

    def _min_int(key: str, default: int) -> int:
        values = [int(p.get(key, default)) for p in levels if key in p]
        return min(values) if values else default

    def _min_float(key: str, default: float) -> float:
        values = [float(p.get(key, default)) for p in levels if key in p]
        return min(values) if values else default

    def _intersect(key: str) -> frozenset[str]:
        sets = [frozenset(p.get(key, ())) for p in levels if key in p]
        if not sets:
            return frozenset()
        result = sets[0]
        for s in sets[1:]:
            result = result & s
        return result

    def _union(key: str) -> frozenset[str]:
        sets = [frozenset(p.get(key, ())) for p in levels if key in p]
        result = frozenset()
        for s in sets:
            result = result | s
        return result

    def _lowest_risk() -> str:
        values = [str(p.get("max_risk_level", "MEDIUM")) for p in levels if "max_risk_level" in p]
        if not values:
            return "MEDIUM"
        return min(values, key=lambda v: RISK_LEVELS.get(v, 2))

    def _any_requires(key: str, default: bool = True) -> bool:
        """Boolean flag: if any level requires it, it is required (conservative)."""
        values = [bool(p.get(key, default)) for p in levels if key in p]
        return any(values) if values else default

    return EffectivePolicy(
        max_children=_min_int("max_children", 10),
        max_concurrent_children=_min_int("max_concurrent_children", 4),
        max_total_runs=_min_int("max_total_runs", 20),
        max_depth=_min_int("max_depth", 3),
        max_token_budget=_min_int("max_token_budget", 500_000),
        max_cost_budget_usd=_min_float("max_cost_budget_usd", 50.0),
        max_execution_seconds=_min_int("max_execution_seconds", 3600),
        allowed_agents=_intersect("allowed_agents"),
        denied_agents=_union("denied_agents"),
        allowed_tools=_intersect("allowed_tools"),
        denied_tools=_union("denied_tools"),
        max_risk_level=_lowest_risk(),
        require_approval=_any_requires("require_approval"),
    )


def check_agent_allowed(policy: EffectivePolicy, agent_id: str) -> None:
    """Raise PolicyViolation if agent is not allowed."""
    if not policy.may_use_agent(agent_id):
        raise PolicyViolation(f"Agent {agent_id} is not allowed by policy")


def check_tool_allowed(policy: EffectivePolicy, tool_name: str) -> None:
    """Raise PolicyViolation if tool is not allowed."""
    if not policy.may_use_tool(tool_name):
        raise PolicyViolation(f"Tool {tool_name} is not allowed by policy")


def check_risk_level(policy: EffectivePolicy, risk_level: str) -> None:
    """Raise PolicyViolation if risk level exceeds ceiling."""
    if not policy.risk_within_ceiling(risk_level):
        raise PolicyViolation(
            f"Risk level {risk_level} exceeds policy ceiling {policy.max_risk_level}"
        )

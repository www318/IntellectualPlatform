"""Delegation policy: what a delegation is *allowed* to do.

Policy is not budget. This module answers "may this parent delegate to this
target, this deep, with this much risk?" — never "is there budget left", which
is :mod:`services.agent_runtime.budget_reservation`'s job.

Two rules shape everything here:

1. **Effective policy is the strictest of parent and child.** A child cannot
   raise its own ceiling by being configured more permissively than the parent
   that delegated to it. Depth, token, cost and concurrency all take the
   minimum; the risk ceiling takes the lower risk; the allowlist is an
   intersection and the denylist a union.

2. **The server decides.** A planner may name any Agent it has heard of. Only
   :func:`validate_target` decides whether that Agent may actually be used.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Sequence

from services.agent_runtime.delegation_errors import DelegationDenied

RISK_ORDER = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}

#: Process ceiling. The schema allows depth 0..4; anything above this is clamped
#: even if a stored policy asks for more.
MAX_DELEGATION_DEPTH = 4

DEFAULT_MAX_DEPTH = 1
DEFAULT_MAX_CHILDREN = 8
DEFAULT_MAX_TOTAL_RUNS = 20
DEFAULT_MAX_CONCURRENT_CHILDREN = 4
DEFAULT_MAX_EXECUTION_SECONDS = 600


def risk_rank(value: str) -> int:
    return RISK_ORDER.get(str(value or "").upper(), RISK_ORDER["MEDIUM"])


@dataclass(frozen=True)
class DelegationPolicy:
    """Effective policy for one delegation scope."""

    max_depth: int = DEFAULT_MAX_DEPTH
    max_children: int = DEFAULT_MAX_CHILDREN
    max_total_runs: int = DEFAULT_MAX_TOTAL_RUNS
    max_concurrent_children: int = DEFAULT_MAX_CONCURRENT_CHILDREN

    allowed_agent_ids: frozenset[str] | None = None
    denied_agent_ids: frozenset[str] = frozenset()
    allowed_team_ids: frozenset[str] = frozenset()
    require_target_in_team: bool = False

    child_risk_ceiling: str = "MEDIUM"
    allow_recursive_delegation: bool = True

    #: ``None`` means unlimited — an operator who set no ceiling did not intend one.
    max_token_budget: int | None = None
    max_cost_budget_usd: Decimal | None = None
    max_execution_seconds: int = DEFAULT_MAX_EXECUTION_SECONDS

    # ---- construction ---------------------------------------------------

    @classmethod
    def from_row(cls, row: Any) -> "DelegationPolicy":
        if row is None:
            return cls()
        allowed = row["allowed_target_agent_ids"]
        denied = row["deny_target_agent_ids"]
        teams = row["allowed_team_ids"] if "allowed_team_ids" in row.keys() else None
        token_budget = row["max_token_budget"] if "max_token_budget" in row.keys() else None
        cost_budget = row["max_cost_budget_usd"] if "max_cost_budget_usd" in row.keys() else None
        return cls(
            max_depth=int(row["max_depth"] or DEFAULT_MAX_DEPTH),
            max_children=int(row["max_children"] or DEFAULT_MAX_CHILDREN),
            max_total_runs=int(row["max_total_runs"] or DEFAULT_MAX_TOTAL_RUNS),
            max_concurrent_children=int(
                row["max_concurrent_children"] if "max_concurrent_children" in row.keys() else DEFAULT_MAX_CONCURRENT_CHILDREN
            ) or DEFAULT_MAX_CONCURRENT_CHILDREN,
            allowed_agent_ids=frozenset(str(x) for x in allowed) if allowed else None,
            denied_agent_ids=frozenset(str(x) for x in denied or ()),
            allowed_team_ids=frozenset(str(x) for x in teams or ()),
            require_target_in_team=bool(row["require_target_in_team"]),
            child_risk_ceiling=str(row["max_child_risk_level"] or "MEDIUM"),
            allow_recursive_delegation=bool(
                row["allow_recursive_delegation"]
                if "allow_recursive_delegation" in row.keys() else True
            ),
            max_token_budget=int(token_budget) if token_budget is not None else None,
            max_cost_budget_usd=Decimal(str(cost_budget)) if cost_budget is not None else None,
            max_execution_seconds=int(
                row["max_execution_seconds"] if "max_execution_seconds" in row.keys() else DEFAULT_MAX_EXECUTION_SECONDS
            ) or DEFAULT_MAX_EXECUTION_SECONDS,
        )

    # ---- composition ----------------------------------------------------

    def inherit(self, parent: "DelegationPolicy") -> "DelegationPolicy":
        """Combine a child's own policy with the parent's.

        The child can only narrow what the parent allows. Every scalar ceiling
        takes the minimum; the allowlist is intersected (a target must be legal
        for both); the denylist is the union; the risk ceiling is whichever is
        lower; recursion is allowed only if both allow it.
        """
        allowed: frozenset[str] | None
        if self.allowed_agent_ids is None:
            allowed = parent.allowed_agent_ids
        elif parent.allowed_agent_ids is None:
            allowed = self.allowed_agent_ids
        else:
            allowed = self.allowed_agent_ids & parent.allowed_agent_ids

        def floor(a: int | None, b: int | None) -> int | None:
            if a is None:
                return b
            if b is None:
                return a
            return min(a, b)

        def money_floor(a: Decimal | None, b: Decimal | None) -> Decimal | None:
            if a is None:
                return b
            if b is None:
                return a
            return min(a, b)

        return replace(
            self,
            max_depth=max(1, min(self.max_depth, parent.max_depth, MAX_DELEGATION_DEPTH)),
            max_children=max(1, min(self.max_children, parent.max_children)),
            max_total_runs=max(1, min(self.max_total_runs, parent.max_total_runs)),
            max_concurrent_children=max(
                1, min(self.max_concurrent_children, parent.max_concurrent_children)
            ),
            allowed_agent_ids=allowed,
            denied_agent_ids=self.denied_agent_ids | parent.denied_agent_ids,
            allowed_team_ids=self.allowed_team_ids & parent.allowed_team_ids
            if (self.allowed_team_ids and parent.allowed_team_ids)
            else (self.allowed_team_ids or parent.allowed_team_ids),
            child_risk_ceiling=(
                self.child_risk_ceiling
                if risk_rank(self.child_risk_ceiling) <= risk_rank(parent.child_risk_ceiling)
                else parent.child_risk_ceiling
            ),
            allow_recursive_delegation=(
                self.allow_recursive_delegation and parent.allow_recursive_delegation
            ),
            max_token_budget=floor(self.max_token_budget, parent.max_token_budget),
            max_cost_budget_usd=money_floor(self.max_cost_budget_usd, parent.max_cost_budget_usd),
            max_execution_seconds=max(
                1, min(self.max_execution_seconds, parent.max_execution_seconds)
            ),
        )

    # ---- evaluation -----------------------------------------------------

    def may_target(self, agent_id: str) -> bool:
        if agent_id in self.denied_agent_ids:
            return False
        if self.allowed_agent_ids is not None and agent_id not in self.allowed_agent_ids:
            return False
        return True

    def child_risk_ceiling_rank(self) -> int:
        """The effective risk ceiling a child may be given.

        Never above MEDIUM: a permissive stored value is a request, not a grant.
        """
        return min(risk_rank(self.child_risk_ceiling), RISK_ORDER["MEDIUM"])

    def child_risk_ceiling_label(self) -> str:
        ceiling = self.child_risk_ceiling_rank()
        for label, rank in RISK_ORDER.items():
            if rank == ceiling:
                return label
        return "MEDIUM"


def load_policy(db, tenant_id: str, agent_id: str) -> DelegationPolicy:
    """Read the stored policy for one Agent, falling back to the defaults."""
    row = db.execute(
        "SELECT max_depth,max_children,max_total_runs,max_concurrent_children,"
        "allowed_target_agent_ids,deny_target_agent_ids,allowed_team_ids,"
        "require_target_in_team,max_child_risk_level,allow_recursive_delegation,"
        "max_token_budget,max_cost_budget_usd,max_execution_seconds "
        "FROM agent_delegation_policies WHERE tenant_id=? AND agent_id=? AND enabled=TRUE",
        (tenant_id, agent_id),
    ).fetchone()
    return DelegationPolicy.from_row(row)


def validate_target(
    policy: DelegationPolicy,
    *,
    parent_run: Any,
    target_agent_id: str,
    parent_agent_id: str,
    target_risk_level: str = "MEDIUM",
    target_team_ids: Sequence[str] = (),
) -> None:
    """Refuse a delegation the policy does not allow. Raises ``DelegationDenied``.

    ``parent_run`` is anything with ``parent_run_id`` and ``delegation_depth``
    attributes or mapping keys — the run row, or a lightweight stand-in.
    """
    def field_of(value: Any, name: str, default: Any = None) -> Any:
        if isinstance(value, dict):
            return value.get(name, default)
        if hasattr(value, "keys") and callable(value.keys):
            try:
                return value[name]
            except Exception:
                return getattr(value, name, default)
        return getattr(value, name, default)

    if not target_agent_id:
        raise DelegationDenied("delegate step has no target Agent")
    if target_agent_id == parent_agent_id:
        raise DelegationDenied("An Agent cannot delegate to itself")
    if not policy.may_target(target_agent_id):
        raise DelegationDenied("Delegation policy does not allow this target Agent")

    depth = int(field_of(parent_run, "delegation_depth", 0) or 0)
    has_parent = bool(field_of(parent_run, "parent_run_id"))
    if has_parent and not policy.allow_recursive_delegation:
        raise DelegationDenied("Recursive delegation is disabled for this Agent")
    if depth >= policy.max_depth:
        raise DelegationDenied(f"Maximum delegation depth ({policy.max_depth}) exceeded")

    if risk_rank(target_risk_level) > policy.child_risk_ceiling_rank():
        raise DelegationDenied(
            f"Target Agent risk {target_risk_level} exceeds the policy ceiling "
            f"{policy.child_risk_ceiling_label()}"
        )

    if policy.require_target_in_team or policy.allowed_team_ids:
        membership = set(target_team_ids)
        if policy.allowed_team_ids:
            if not membership & policy.allowed_team_ids:
                raise DelegationDenied("Target Agent is not in an allowed team")
        elif policy.require_target_in_team and not membership:
            raise DelegationDenied("Target Agent is not a member of the required team")


__all__ = [
    "DelegationPolicy",
    "load_policy",
    "validate_target",
    "risk_rank",
    "RISK_ORDER",
    "MAX_DELEGATION_DEPTH",
]

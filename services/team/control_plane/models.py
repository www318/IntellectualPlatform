"""Domain models for Team Control Plane.

Separates configuration (TeamDefinition, TeamVersion) from execution
(TeamRun, TeamTask). Configuration is immutable once versioned; execution
binds to a specific version at creation time.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .states import AgentRunState, TeamRunState, TeamTaskState


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical_json(obj: Any) -> str:
    """Deterministic JSON serialization for hashing."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)


def _config_hash(config: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(config).encode("utf-8")).hexdigest()


# ─── Configuration Models ────────────────────────────────────────────────────


@dataclass(frozen=True)
class TeamMemberBinding:
    """A member's binding to a specific Agent Version within a team version."""

    agent_id: str
    agent_version_id: str
    role: str = "member"
    execution_order: int = 0
    config_override: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "agent_version_id": self.agent_version_id,
            "role": self.role,
            "execution_order": self.execution_order,
            "config_override": self.config_override,
        }


@dataclass(frozen=True)
class TeamPolicy:
    """Team-level execution policy. Cannot expand parent authorization."""

    max_children: int = 10
    max_concurrent_children: int = 4
    max_total_runs: int = 20
    max_depth: int = 3
    max_token_budget: int = 500_000
    max_cost_budget_usd: float = 50.0
    max_execution_seconds: int = 3600
    allowed_agents: tuple[str, ...] = ()
    denied_agents: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    denied_tools: tuple[str, ...] = ()
    max_risk_level: str = "MEDIUM"
    require_approval: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_children": self.max_children,
            "max_concurrent_children": self.max_concurrent_children,
            "max_total_runs": self.max_total_runs,
            "max_depth": self.max_depth,
            "max_token_budget": self.max_token_budget,
            "max_cost_budget_usd": self.max_cost_budget_usd,
            "max_execution_seconds": self.max_execution_seconds,
            "allowed_agents": list(self.allowed_agents),
            "denied_agents": list(self.denied_agents),
            "allowed_tools": list(self.allowed_tools),
            "denied_tools": list(self.denied_tools),
            "max_risk_level": self.max_risk_level,
            "require_approval": self.require_approval,
        }


@dataclass(frozen=True)
class TeamDefinition:
    """Mutable team definition (template). Changes create new TeamVersion."""

    id: str
    tenant_id: str
    name: str
    description: str = ""
    supervisor_agent_id: str = ""
    max_parallel: int = 3
    max_tasks: int = 6
    created_by: str = ""
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)


@dataclass(frozen=True)
class TeamVersion:
    """Immutable team configuration snapshot.

    Once created, never modified. Team Run binds to one TeamVersion.
    """

    id: str
    tenant_id: str
    team_id: str
    version_number: int
    members: tuple[TeamMemberBinding, ...]
    policy: TeamPolicy
    config_snapshot: dict[str, Any]
    config_hash: str
    created_by: str = ""
    created_at: datetime = field(default_factory=_now)

    @classmethod
    def create(
        cls,
        *,
        tenant_id: str,
        team_id: str,
        version_number: int,
        members: list[TeamMemberBinding],
        policy: TeamPolicy,
        created_by: str = "",
    ) -> "TeamVersion":
        """Create a new immutable TeamVersion with deterministic hash."""
        snapshot = {
            "team_id": team_id,
            "version_number": version_number,
            "members": [m.to_dict() for m in sorted(members, key=lambda m: m.execution_order)],
            "policy": policy.to_dict(),
        }
        return cls(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            team_id=team_id,
            version_number=version_number,
            members=tuple(sorted(members, key=lambda m: m.execution_order)),
            policy=policy,
            config_snapshot=snapshot,
            config_hash=_config_hash(snapshot),
            created_by=created_by,
        )


# ─── Execution Models ────────────────────────────────────────────────────────


@dataclass
class TeamRun:
    """A team execution instance. Binds to one TeamVersion at creation."""

    id: str
    tenant_id: str
    team_id: str
    team_version_id: str
    objective: str
    state: TeamRunState = TeamRunState.CREATED
    config_snapshot: dict[str, Any] = field(default_factory=dict)
    policy_snapshot: dict[str, Any] = field(default_factory=dict)
    supervisor_run_id: str = ""
    final_answer: str = ""
    error: str = ""
    created_by: str = ""
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime = field(default_factory=_now)

    @property
    def is_terminal(self) -> bool:
        from .states import TERMINAL_TEAM_RUN_STATES
        return self.state in TERMINAL_TEAM_RUN_STATES


@dataclass
class TeamTask:
    """A task within a team run."""

    id: str
    tenant_id: str
    team_run_id: str
    task_key: str
    title: str = ""
    instruction: str = ""
    agent_id: str = ""
    agent_version_id: str = ""
    depends_on: tuple[str, ...] = ()
    state: TeamTaskState = TeamTaskState.PENDING
    child_run_id: str = ""
    result_summary: str = ""
    error: str = ""
    attempt_number: int = 1
    started_at: datetime | None = None
    completed_at: datetime | None = None

    @property
    def is_terminal(self) -> bool:
        from .states import TERMINAL_TEAM_TASK_STATES
        return self.state in TERMINAL_TEAM_TASK_STATES


@dataclass
class TeamApproval:
    """Human approval record linked to a specific task and action."""

    id: str
    tenant_id: str
    team_run_id: str
    team_task_id: str
    agent_run_id: str = ""
    approval_type: str = "tool_execution"
    status: str = "pending"
    requested_action: str = ""
    requested_by: str = ""
    decided_by: str = ""
    decision_reason: str = ""
    request_fingerprint: str = ""
    expires_at: datetime | None = None
    created_at: datetime = field(default_factory=_now)
    decided_at: datetime | None = None


@dataclass
class TeamEvent:
    """Lifecycle event for audit and SSE streaming."""

    tenant_id: str
    team_run_id: str
    sequence: int
    event_type: str
    payload: dict[str, Any] = field(default_factory=dict)
    occurred_at: datetime = field(default_factory=_now)

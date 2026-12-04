"""Agent Team Control Plane — domain models and state machines.

Separates configuration (TeamDefinition, TeamVersion) from execution
(TeamRun, TeamTask). Key invariants:

- Team Version is immutable once created.
- Team Run binds to a specific Team Version at creation.
- State transitions are deterministic and idempotent.
- Terminal states (SUCCEEDED/FAILED/CANCELLED) are irreversible.
- Team Run / Team Task / Agent Run states are independent.
"""
from __future__ import annotations

from .models import (
    TeamDefinition,
    TeamVersion,
    TeamMemberBinding,
    TeamPolicy,
    TeamRun,
    TeamTask,
    TeamApproval,
    TeamEvent,
)
from .states import (
    TeamRunState,
    TeamTaskState,
    AgentRunState,
    TeamRunAction,
    TeamTaskAction,
    AgentRunAction,
    TERMINAL_TEAM_RUN_STATES,
    TERMINAL_TEAM_TASK_STATES,
    TERMINAL_AGENT_RUN_STATES,
)
from .transitions import (
    transition_team_run,
    transition_team_task,
    transition_agent_run,
    InvalidTransition,
)
from .invariants import (
    check_team_run_invariants,
    check_team_task_invariants,
    check_no_duplicate_members,
    check_version_consistency,
    InvariantViolation,
)
from .versioning import (
    create_team_version,
    get_team_version,
    resolve_agent_version,
    VersionConflict,
)
from .policy_engine import (
    EffectivePolicy,
    resolve_team_policy,
    check_agent_allowed,
    check_tool_allowed,
    check_risk_level,
    PolicyViolation,
)
from .lifecycle_controller import (
    request_pause,
    complete_pause,
    resume,
    complete_resume,
    cancel,
    LifecycleError,
)
from .failure_policy import (
    FailureStrategy,
    TeamFailurePolicy,
    decide_failure_action,
    create_retry_attempt,
)
from .reconciliation import (
    scan_stuck_team_runs,
    scan_stuck_team_tasks,
    scan_pending_approvals,
    reconcile_once,
)

__all__ = [
    # Models
    "TeamDefinition",
    "TeamVersion",
    "TeamMemberBinding",
    "TeamPolicy",
    "TeamRun",
    "TeamTask",
    "TeamApproval",
    "TeamEvent",
    # States
    "TeamRunState",
    "TeamTaskState",
    "AgentRunState",
    "TeamRunAction",
    "TeamTaskAction",
    "AgentRunAction",
    "TERMINAL_TEAM_RUN_STATES",
    "TERMINAL_TEAM_TASK_STATES",
    "TERMINAL_AGENT_RUN_STATES",
    # Transitions
    "transition_team_run",
    "transition_team_task",
    "transition_agent_run",
    "InvalidTransition",
    # Invariants
    "check_team_run_invariants",
    "check_team_task_invariants",
    "check_no_duplicate_members",
    "check_version_consistency",
    "InvariantViolation",
]

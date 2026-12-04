"""State enums for Team Run, Team Task, and Agent Run.

Three independent state machines. Do NOT mix them:

- TeamRunState: lifecycle of a team execution.
- TeamTaskState: lifecycle of a single task within a team run.
- AgentRunState: lifecycle of an individual agent run (reuses existing).
"""
from __future__ import annotations

from enum import Enum


class TeamRunState(str, Enum):
    """Team Run lifecycle.

    CREATED → QUEUED → RUNNING → SUCCEEDED/FAILED/CANCELLED
                              ↘ PAUSING → PAUSED → RESUMING → RUNNING
                              ↘ WAITING_APPROVAL → RUNNING
    """

    CREATED = "CREATED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PAUSING = "PAUSING"
    PAUSED = "PAUSED"
    RESUMING = "RESUMING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class TeamTaskState(str, Enum):
    """Team Task lifecycle.

    PENDING → ASSIGNED → RUNNING → SUCCEEDED/FAILED/CANCELLED
                                ↘ WAITING_APPROVAL → RUNNING
    """

    PENDING = "PENDING"
    ASSIGNED = "ASSIGNED"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class AgentRunState(str, Enum):
    """Agent Run lifecycle (matches existing agent_runs.status).

    queued → running → completed/failed/cancelled
    """

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


# ─── Terminal States ─────────────────────────────────────────────────────────

TERMINAL_TEAM_RUN_STATES = frozenset({
    TeamRunState.SUCCEEDED,
    TeamRunState.FAILED,
    TeamRunState.CANCELLED,
})

TERMINAL_TEAM_TASK_STATES = frozenset({
    TeamTaskState.SUCCEEDED,
    TeamTaskState.FAILED,
    TeamTaskState.CANCELLED,
})

TERMINAL_AGENT_RUN_STATES = frozenset({
    AgentRunState.COMPLETED,
    AgentRunState.FAILED,
    AgentRunState.CANCELLED,
})


# ─── Actions ─────────────────────────────────────────────────────────────────


class TeamRunAction(str, Enum):
    """Actions that trigger Team Run state transitions."""

    QUEUE = "QUEUE"
    START = "START"
    PAUSE = "PAUSE"
    COMPLETE_PAUSING = "COMPLETE_PAUSING"
    RESUME = "RESUME"
    COMPLETE_RESUMING = "COMPLETE_RESUMING"
    WAIT_APPROVAL = "WAIT_APPROVAL"
    RESUME_FROM_APPROVAL = "RESUME_FROM_APPROVAL"
    SUCCEED = "SUCCEED"
    FAIL = "FAIL"
    CANCEL = "CANCEL"


class TeamTaskAction(str, Enum):
    """Actions that trigger Team Task state transitions."""

    ASSIGN = "ASSIGN"
    START = "START"
    WAIT_APPROVAL = "WAIT_APPROVAL"
    RESUME_FROM_APPROVAL = "RESUME_FROM_APPROVAL"
    SUCCEED = "SUCCEED"
    FAIL = "FAIL"
    CANCEL = "CANCEL"


class AgentRunAction(str, Enum):
    """Actions that trigger Agent Run state transitions."""

    START = "START"
    COMPLETE = "COMPLETE"
    FAIL = "FAIL"
    CANCEL = "CANCEL"

"""Deterministic state transition functions.

Every transition is a pure function: (current_state, action) → new_state.
Terminal states are irreversible. Invalid transitions raise InvalidTransition.

Transition functions are idempotent: applying the same action to a state that
already reflects the action returns the same state (no-op), not an error.
"""
from __future__ import annotations

from .states import (
    AgentRunAction,
    AgentRunState,
    TeamRunAction,
    TeamRunState,
    TeamTaskAction,
    TeamTaskState,
    TERMINAL_AGENT_RUN_STATES,
    TERMINAL_TEAM_RUN_STATES,
    TERMINAL_TEAM_TASK_STATES,
)


class InvalidTransition(Exception):
    """The requested state transition is not allowed."""

    def __init__(self, current: str, action: str, allowed: list[str] | None = None):
        self.current = current
        self.action = action
        self.allowed = allowed or []
        msg = f"cannot apply {action!r} to state {current!r}"
        if self.allowed:
            msg += f"; allowed actions: {self.allowed}"
        super().__init__(msg)


# ─── Team Run Transitions ────────────────────────────────────────────────────

_TEAM_RUN_TRANSITIONS: dict[tuple[TeamRunState, TeamRunAction], TeamRunState] = {
    (TeamRunState.CREATED, TeamRunAction.QUEUE): TeamRunState.QUEUED,
    (TeamRunState.CREATED, TeamRunAction.CANCEL): TeamRunState.CANCELLED,
    (TeamRunState.QUEUED, TeamRunAction.START): TeamRunState.RUNNING,
    (TeamRunState.QUEUED, TeamRunAction.CANCEL): TeamRunState.CANCELLED,
    (TeamRunState.RUNNING, TeamRunAction.PAUSE): TeamRunState.PAUSING,
    (TeamRunState.RUNNING, TeamRunAction.WAIT_APPROVAL): TeamRunState.WAITING_APPROVAL,
    (TeamRunState.RUNNING, TeamRunAction.SUCCEED): TeamRunState.SUCCEEDED,
    (TeamRunState.RUNNING, TeamRunAction.FAIL): TeamRunState.FAILED,
    (TeamRunState.RUNNING, TeamRunAction.CANCEL): TeamRunState.CANCELLED,
    (TeamRunState.PAUSING, TeamRunAction.COMPLETE_PAUSING): TeamRunState.PAUSED,
    (TeamRunState.PAUSING, TeamRunAction.CANCEL): TeamRunState.CANCELLED,
    (TeamRunState.PAUSED, TeamRunAction.RESUME): TeamRunState.RESUMING,
    (TeamRunState.PAUSED, TeamRunAction.CANCEL): TeamRunState.CANCELLED,
    (TeamRunState.RESUMING, TeamRunAction.COMPLETE_RESUMING): TeamRunState.RUNNING,
    (TeamRunState.RESUMING, TeamRunAction.CANCEL): TeamRunState.CANCELLED,
    (TeamRunState.WAITING_APPROVAL, TeamRunAction.RESUME_FROM_APPROVAL): TeamRunState.RUNNING,
    (TeamRunState.WAITING_APPROVAL, TeamRunAction.CANCEL): TeamRunState.CANCELLED,
    (TeamRunState.WAITING_APPROVAL, TeamRunAction.FAIL): TeamRunState.FAILED,
}


def transition_team_run(current: TeamRunState, action: TeamRunAction) -> TeamRunState:
    """Apply a state transition to a Team Run.

    Idempotent: if the action is already reflected in the current state
    (e.g., SUCCEED on SUCCEEDED), returns the current state unchanged.
    """
    # Idempotent no-ops
    if action == TeamRunAction.SUCCEED and current == TeamRunState.SUCCEEDED:
        return current
    if action == TeamRunAction.FAIL and current == TeamRunState.FAILED:
        return current
    if action == TeamRunAction.CANCEL and current == TeamRunState.CANCELLED:
        return current

    # Terminal states are irreversible
    if current in TERMINAL_TEAM_RUN_STATES:
        raise InvalidTransition(
            current.value, action.value,
            allowed=["(terminal state — no transitions allowed)"],
        )

    key = (current, action)
    if key not in _TEAM_RUN_TRANSITIONS:
        allowed = [
            a.value for (s, a) in _TEAM_RUN_TRANSITIONS if s == current
        ]
        raise InvalidTransition(current.value, action.value, allowed=allowed)
    return _TEAM_RUN_TRANSITIONS[key]


# ─── Team Task Transitions ───────────────────────────────────────────────────

_TEAM_TASK_TRANSITIONS: dict[tuple[TeamTaskState, TeamTaskAction], TeamTaskState] = {
    (TeamTaskState.PENDING, TeamTaskAction.ASSIGN): TeamTaskState.ASSIGNED,
    (TeamTaskState.PENDING, TeamTaskAction.CANCEL): TeamTaskState.CANCELLED,
    (TeamTaskState.ASSIGNED, TeamTaskAction.START): TeamTaskState.RUNNING,
    (TeamTaskState.ASSIGNED, TeamTaskAction.CANCEL): TeamTaskState.CANCELLED,
    (TeamTaskState.RUNNING, TeamTaskAction.WAIT_APPROVAL): TeamTaskState.WAITING_APPROVAL,
    (TeamTaskState.RUNNING, TeamTaskAction.SUCCEED): TeamTaskState.SUCCEEDED,
    (TeamTaskState.RUNNING, TeamTaskAction.FAIL): TeamTaskState.FAILED,
    (TeamTaskState.RUNNING, TeamTaskAction.CANCEL): TeamTaskState.CANCELLED,
    (TeamTaskState.WAITING_APPROVAL, TeamTaskAction.RESUME_FROM_APPROVAL): TeamTaskState.RUNNING,
    (TeamTaskState.WAITING_APPROVAL, TeamTaskAction.CANCEL): TeamTaskState.CANCELLED,
    (TeamTaskState.WAITING_APPROVAL, TeamTaskAction.FAIL): TeamTaskState.FAILED,
}


def transition_team_task(current: TeamTaskState, action: TeamTaskAction) -> TeamTaskState:
    """Apply a state transition to a Team Task. Idempotent."""
    if action == TeamTaskAction.SUCCEED and current == TeamTaskState.SUCCEEDED:
        return current
    if action == TeamTaskAction.FAIL and current == TeamTaskState.FAILED:
        return current
    if action == TeamTaskAction.CANCEL and current == TeamTaskState.CANCELLED:
        return current

    if current in TERMINAL_TEAM_TASK_STATES:
        raise InvalidTransition(
            current.value, action.value,
            allowed=["(terminal state — no transitions allowed)"],
        )

    key = (current, action)
    if key not in _TEAM_TASK_TRANSITIONS:
        allowed = [
            a.value for (s, a) in _TEAM_TASK_TRANSITIONS if s == current
        ]
        raise InvalidTransition(current.value, action.value, allowed=allowed)
    return _TEAM_TASK_TRANSITIONS[key]


# ─── Agent Run Transitions ───────────────────────────────────────────────────

_AGENT_RUN_TRANSITIONS: dict[tuple[AgentRunState, AgentRunAction], AgentRunState] = {
    (AgentRunState.QUEUED, AgentRunAction.START): AgentRunState.RUNNING,
    (AgentRunState.QUEUED, AgentRunAction.CANCEL): AgentRunState.CANCELLED,
    (AgentRunState.RUNNING, AgentRunAction.COMPLETE): AgentRunState.COMPLETED,
    (AgentRunState.RUNNING, AgentRunAction.FAIL): AgentRunState.FAILED,
    (AgentRunState.RUNNING, AgentRunAction.CANCEL): AgentRunState.CANCELLED,
}


def transition_agent_run(current: AgentRunState, action: AgentRunAction) -> AgentRunState:
    """Apply a state transition to an Agent Run. Idempotent."""
    if action == AgentRunAction.COMPLETE and current == AgentRunState.COMPLETED:
        return current
    if action == AgentRunAction.FAIL and current == AgentRunState.FAILED:
        return current
    if action == AgentRunAction.CANCEL and current == AgentRunState.CANCELLED:
        return current

    if current in TERMINAL_AGENT_RUN_STATES:
        raise InvalidTransition(
            current.value, action.value,
            allowed=["(terminal state — no transitions allowed)"],
        )

    key = (current, action)
    if key not in _AGENT_RUN_TRANSITIONS:
        allowed = [
            a.value for (s, a) in _AGENT_RUN_TRANSITIONS if s == current
        ]
        raise InvalidTransition(current.value, action.value, allowed=allowed)
    return _AGENT_RUN_TRANSITIONS[key]

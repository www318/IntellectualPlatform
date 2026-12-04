"""Invariant checks for Team Control Plane.

Invariants are assertions that must hold at every state boundary. They are
checked before and after state transitions to catch bugs early.
"""
from __future__ import annotations

from .states import (
    TERMINAL_TEAM_RUN_STATES,
    TERMINAL_TEAM_TASK_STATES,
    TeamRunState,
    TeamTaskState,
)


class InvariantViolation(Exception):
    """A domain invariant was violated."""


def check_team_run_invariants(
    *,
    state: TeamRunState,
    team_version_id: str,
    config_snapshot: dict,
    policy_snapshot: dict,
    started_at=None,
    completed_at=None,
) -> None:
    """Check Team Run invariants.

    Raises InvariantViolation if any invariant is violated.
    """
    # 1. Every Team Run must have a version binding
    if not team_version_id:
        raise InvariantViolation("Team Run must have a team_version_id")

    # 2. Every Team Run must have config and policy snapshots
    if not config_snapshot:
        raise InvariantViolation("Team Run must have a config_snapshot")
    if not policy_snapshot:
        raise InvariantViolation("Team Run must have a policy_snapshot")

    # 3. Terminal states must have completed_at
    if state in TERMINAL_TEAM_RUN_STATES and completed_at is None:
        raise InvariantViolation(f"Team Run in {state.value} must have completed_at")

    # 4. Non-CREATED states must have started_at
    if state not in (TeamRunState.CREATED,) and started_at is None:
        raise InvariantViolation(f"Team Run in {state.value} must have started_at")

    # 5. PAUSED implies the run was started
    if state in (TeamRunState.PAUSED, TeamRunState.PAUSING, TeamRunState.RESUMING):
        if started_at is None:
            raise InvariantViolation(f"Team Run in {state.value} must have been started")


def check_team_task_invariants(
    *,
    state: TeamTaskState,
    team_run_id: str,
    agent_id: str,
    agent_version_id: str,
    attempt_number: int,
    started_at=None,
    completed_at=None,
) -> None:
    """Check Team Task invariants.

    Raises InvariantViolation if any invariant is violated.
    """
    # 1. Every Team Task must belong to a Team Run
    if not team_run_id:
        raise InvariantViolation("Team Task must have a team_run_id")

    # 2. ASSIGNED and beyond must have agent_id and agent_version_id
    if state not in (TeamTaskState.PENDING,):
        if not agent_id:
            raise InvariantViolation(f"Team Task in {state.value} must have agent_id")
        if not agent_version_id:
            raise InvariantViolation(f"Team Task in {state.value} must have agent_version_id")

    # 3. Terminal states must have completed_at
    if state in TERMINAL_TEAM_TASK_STATES and completed_at is None:
        raise InvariantViolation(f"Team Task in {state.value} must have completed_at")

    # 4. RUNNING and beyond must have started_at
    if state in (
        TeamTaskState.RUNNING,
        TeamTaskState.WAITING_APPROVAL,
    ) and started_at is None:
        raise InvariantViolation(f"Team Task in {state.value} must have started_at")

    # 5. attempt_number must be positive
    if attempt_number < 1:
        raise InvariantViolation("attempt_number must be >= 1")


def check_no_duplicate_members(members: list) -> None:
    """Check that no agent appears twice in a team version."""
    seen = set()
    for m in members:
        if m.agent_id in seen:
            raise InvariantViolation(f"Duplicate agent_id in team members: {m.agent_id}")
        seen.add(m.agent_id)


def check_version_consistency(
    *,
    config_hash: str,
    config_snapshot: dict,
) -> None:
    """Check that config_hash matches config_snapshot."""
    import hashlib
    import json

    canonical = json.dumps(config_snapshot, sort_keys=True, ensure_ascii=False, default=str)
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if config_hash != expected:
        raise InvariantViolation(
            f"config_hash mismatch: expected {expected}, got {config_hash}"
        )

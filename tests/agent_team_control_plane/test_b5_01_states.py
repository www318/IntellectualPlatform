"""B5-01: Control Plane domain model and state machine tests.

Verifies:
- State transition matrix is complete.
- Terminal states are irreversible.
- Team/Task/Agent Run states are independent.
- Idempotent state transitions.
- Domain model invariants.
"""
from __future__ import annotations

import pytest

from services.team.control_plane import (
    AgentRunAction,
    AgentRunState,
    InvalidTransition,
    InvariantViolation,
    TERMINAL_AGENT_RUN_STATES,
    TERMINAL_TEAM_RUN_STATES,
    TERMINAL_TEAM_TASK_STATES,
    TeamMemberBinding,
    TeamPolicy,
    TeamRunAction,
    TeamRunState,
    TeamTaskAction,
    TeamTaskState,
    TeamVersion,
    check_team_run_invariants,
    check_team_task_invariants,
    check_no_duplicate_members,
    check_version_consistency,
    transition_agent_run,
    transition_team_run,
    transition_team_task,
)


# ─── Team Run State Machine ──────────────────────────────────────────────────

class TestTeamRunTransitions:
    def test_happy_path_created_to_succeeded(self) -> None:
        s = TeamRunState.CREATED
        s = transition_team_run(s, TeamRunAction.QUEUE)
        assert s == TeamRunState.QUEUED
        s = transition_team_run(s, TeamRunAction.START)
        assert s == TeamRunState.RUNNING
        s = transition_team_run(s, TeamRunAction.SUCCEED)
        assert s == TeamRunState.SUCCEEDED

    def test_pause_resume_cycle(self) -> None:
        s = TeamRunState.RUNNING
        s = transition_team_run(s, TeamRunAction.PAUSE)
        assert s == TeamRunState.PAUSING
        s = transition_team_run(s, TeamRunAction.COMPLETE_PAUSING)
        assert s == TeamRunState.PAUSED
        s = transition_team_run(s, TeamRunAction.RESUME)
        assert s == TeamRunState.RESUMING
        s = transition_team_run(s, TeamRunAction.COMPLETE_RESUMING)
        assert s == TeamRunState.RUNNING

    def test_approval_wait_cycle(self) -> None:
        s = TeamRunState.RUNNING
        s = transition_team_run(s, TeamRunAction.WAIT_APPROVAL)
        assert s == TeamRunState.WAITING_APPROVAL
        s = transition_team_run(s, TeamRunAction.RESUME_FROM_APPROVAL)
        assert s == TeamRunState.RUNNING

    def test_cancel_from_any_non_terminal(self) -> None:
        for state in [
            TeamRunState.CREATED,
            TeamRunState.QUEUED,
            TeamRunState.RUNNING,
            TeamRunState.PAUSING,
            TeamRunState.PAUSED,
            TeamRunState.RESUMING,
            TeamRunState.WAITING_APPROVAL,
        ]:
            result = transition_team_run(state, TeamRunAction.CANCEL)
            assert result == TeamRunState.CANCELLED

    def test_terminal_states_are_irreversible(self) -> None:
        # Each terminal state allows only its own idempotent no-op
        assert transition_team_run(TeamRunState.SUCCEEDED, TeamRunAction.SUCCEED) == TeamRunState.SUCCEEDED
        assert transition_team_run(TeamRunState.FAILED, TeamRunAction.FAIL) == TeamRunState.FAILED
        assert transition_team_run(TeamRunState.CANCELLED, TeamRunAction.CANCEL) == TeamRunState.CANCELLED

        # All other actions on terminal states are rejected
        for state in TERMINAL_TEAM_RUN_STATES:
            for action in TeamRunAction:
                if (state, action) in [
                    (TeamRunState.SUCCEEDED, TeamRunAction.SUCCEED),
                    (TeamRunState.FAILED, TeamRunAction.FAIL),
                    (TeamRunState.CANCELLED, TeamRunAction.CANCEL),
                ]:
                    continue
                with pytest.raises(InvalidTransition):
                    transition_team_run(state, action)

    def test_invalid_transition_raises(self) -> None:
        with pytest.raises(InvalidTransition):
            transition_team_run(TeamRunState.CREATED, TeamRunAction.START)
        with pytest.raises(InvalidTransition):
            transition_team_run(TeamRunState.CREATED, TeamRunAction.PAUSE)
        with pytest.raises(InvalidTransition):
            transition_team_run(TeamRunState.QUEUED, TeamRunAction.SUCCEED)

    def test_idempotent_transitions(self) -> None:
        # SUCCEED on SUCCEEDED is a no-op
        assert transition_team_run(TeamRunState.SUCCEEDED, TeamRunAction.SUCCEED) == TeamRunState.SUCCEEDED
        # FAIL on FAILED is a no-op
        assert transition_team_run(TeamRunState.FAILED, TeamRunAction.FAIL) == TeamRunState.FAILED
        # CANCEL on CANCELLED is a no-op
        assert transition_team_run(TeamRunState.CANCELLED, TeamRunAction.CANCEL) == TeamRunState.CANCELLED


# ─── Team Task State Machine ─────────────────────────────────────────────────

class TestTeamTaskTransitions:
    def test_happy_path(self) -> None:
        s = TeamTaskState.PENDING
        s = transition_team_task(s, TeamTaskAction.ASSIGN)
        assert s == TeamTaskState.ASSIGNED
        s = transition_team_task(s, TeamTaskAction.START)
        assert s == TeamTaskState.RUNNING
        s = transition_team_task(s, TeamTaskAction.SUCCEED)
        assert s == TeamTaskState.SUCCEEDED

    def test_approval_cycle(self) -> None:
        s = TeamTaskState.RUNNING
        s = transition_team_task(s, TeamTaskAction.WAIT_APPROVAL)
        assert s == TeamTaskState.WAITING_APPROVAL
        s = transition_team_task(s, TeamTaskAction.RESUME_FROM_APPROVAL)
        assert s == TeamTaskState.RUNNING

    def test_terminal_states_are_irreversible(self) -> None:
        assert transition_team_task(TeamTaskState.SUCCEEDED, TeamTaskAction.SUCCEED) == TeamTaskState.SUCCEEDED
        assert transition_team_task(TeamTaskState.FAILED, TeamTaskAction.FAIL) == TeamTaskState.FAILED
        assert transition_team_task(TeamTaskState.CANCELLED, TeamTaskAction.CANCEL) == TeamTaskState.CANCELLED

        for state in TERMINAL_TEAM_TASK_STATES:
            for action in TeamTaskAction:
                if (state, action) in [
                    (TeamTaskState.SUCCEEDED, TeamTaskAction.SUCCEED),
                    (TeamTaskState.FAILED, TeamTaskAction.FAIL),
                    (TeamTaskState.CANCELLED, TeamTaskAction.CANCEL),
                ]:
                    continue
                with pytest.raises(InvalidTransition):
                    transition_team_task(state, action)

    def test_invalid_transitions(self) -> None:
        with pytest.raises(InvalidTransition):
            transition_team_task(TeamTaskState.PENDING, TeamTaskAction.START)
        with pytest.raises(InvalidTransition):
            transition_team_task(TeamTaskState.PENDING, TeamTaskAction.SUCCEED)


# ─── Agent Run State Machine ─────────────────────────────────────────────────

class TestAgentRunTransitions:
    def test_happy_path(self) -> None:
        s = AgentRunState.QUEUED
        s = transition_agent_run(s, AgentRunAction.START)
        assert s == AgentRunState.RUNNING
        s = transition_agent_run(s, AgentRunAction.COMPLETE)
        assert s == AgentRunState.COMPLETED

    def test_terminal_states_are_irreversible(self) -> None:
        assert transition_agent_run(AgentRunState.COMPLETED, AgentRunAction.COMPLETE) == AgentRunState.COMPLETED
        assert transition_agent_run(AgentRunState.FAILED, AgentRunAction.FAIL) == AgentRunState.FAILED
        assert transition_agent_run(AgentRunState.CANCELLED, AgentRunAction.CANCEL) == AgentRunState.CANCELLED

        for state in TERMINAL_AGENT_RUN_STATES:
            for action in AgentRunAction:
                if (state, action) in [
                    (AgentRunState.COMPLETED, AgentRunAction.COMPLETE),
                    (AgentRunState.FAILED, AgentRunAction.FAIL),
                    (AgentRunState.CANCELLED, AgentRunAction.CANCEL),
                ]:
                    continue
                with pytest.raises(InvalidTransition):
                    transition_agent_run(state, action)


# ─── State Independence ──────────────────────────────────────────────────────

class TestStateIndependence:
    def test_three_state_machines_are_independent(self) -> None:
        """Team Run, Team Task, and Agent Run states are separate enums."""
        # Different enum classes (even if values happen to match)
        assert type(TeamRunState.RUNNING) is not type(TeamTaskState.RUNNING)
        assert type(TeamTaskState.RUNNING) is not type(AgentRunState.RUNNING)
        assert type(TeamRunState.RUNNING) is not type(AgentRunState.RUNNING)
        # Agent Run uses lowercase values
        assert AgentRunState.RUNNING.value == "running"
        assert TeamRunState.RUNNING.value == "RUNNING"

    def test_terminal_states_are_disjoint(self) -> None:
        """Terminal states of different machines are different enum types."""
        # Team Run and Team Task share value strings but are different enum classes
        for s in TERMINAL_TEAM_RUN_STATES:
            assert isinstance(s, TeamRunState)
            assert not isinstance(s, TeamTaskState)
        for s in TERMINAL_TEAM_TASK_STATES:
            assert isinstance(s, TeamTaskState)
            assert not isinstance(s, TeamRunState)
        for s in TERMINAL_AGENT_RUN_STATES:
            assert isinstance(s, AgentRunState)
            # Agent Run uses lowercase values
            assert s.value.islower()


# ─── Domain Model Tests ──────────────────────────────────────────────────────

class TestTeamVersion:
    def test_version_is_immutable(self) -> None:
        """TeamVersion is frozen — cannot be modified after creation."""
        members = [TeamMemberBinding(agent_id="a1", agent_version_id="v1")]
        policy = TeamPolicy()
        version = TeamVersion.create(
            tenant_id="t1", team_id="team1", version_number=1,
            members=members, policy=policy,
        )
        with pytest.raises(AttributeError):
            version.version_number = 2

    def test_same_config_produces_same_hash(self) -> None:
        members = [TeamMemberBinding(agent_id="a1", agent_version_id="v1")]
        policy = TeamPolicy()
        v1 = TeamVersion.create(
            tenant_id="t1", team_id="team1", version_number=1,
            members=members, policy=policy,
        )
        v2 = TeamVersion.create(
            tenant_id="t1", team_id="team1", version_number=1,
            members=members, policy=policy,
        )
        assert v1.config_hash == v2.config_hash

    def test_different_config_produces_different_hash(self) -> None:
        policy = TeamPolicy()
        v1 = TeamVersion.create(
            tenant_id="t1", team_id="team1", version_number=1,
            members=[TeamMemberBinding(agent_id="a1", agent_version_id="v1")],
            policy=policy,
        )
        v2 = TeamVersion.create(
            tenant_id="t1", team_id="team1", version_number=2,
            members=[TeamMemberBinding(agent_id="a1", agent_version_id="v2")],
            policy=policy,
        )
        assert v1.config_hash != v2.config_hash

    def test_member_order_independent_hash(self) -> None:
        """Same members in different order produce same hash."""
        policy = TeamPolicy()
        v1 = TeamVersion.create(
            tenant_id="t1", team_id="team1", version_number=1,
            members=[
                TeamMemberBinding(agent_id="a1", agent_version_id="v1", execution_order=0),
                TeamMemberBinding(agent_id="a2", agent_version_id="v2", execution_order=1),
            ],
            policy=policy,
        )
        v2 = TeamVersion.create(
            tenant_id="t1", team_id="team1", version_number=1,
            members=[
                TeamMemberBinding(agent_id="a2", agent_version_id="v2", execution_order=1),
                TeamMemberBinding(agent_id="a1", agent_version_id="v1", execution_order=0),
            ],
            policy=policy,
        )
        assert v1.config_hash == v2.config_hash


# ─── Invariant Tests ─────────────────────────────────────────────────────────

class TestInvariants:
    def test_team_run_requires_version(self) -> None:
        with pytest.raises(InvariantViolation):
            check_team_run_invariants(
                state=TeamRunState.CREATED,
                team_version_id="",
                config_snapshot={"a": 1},
                policy_snapshot={"b": 2},
            )

    def test_team_run_requires_snapshots(self) -> None:
        with pytest.raises(InvariantViolation):
            check_team_run_invariants(
                state=TeamRunState.CREATED,
                team_version_id="v1",
                config_snapshot={},
                policy_snapshot={"b": 2},
            )

    def test_terminal_team_run_requires_completed_at(self) -> None:
        from datetime import datetime, timezone
        with pytest.raises(InvariantViolation):
            check_team_run_invariants(
                state=TeamRunState.SUCCEEDED,
                team_version_id="v1",
                config_snapshot={"a": 1},
                policy_snapshot={"b": 2},
                started_at=datetime.now(timezone.utc),
                completed_at=None,
            )

    def test_team_task_requires_agent_version(self) -> None:
        with pytest.raises(InvariantViolation):
            check_team_task_invariants(
                state=TeamTaskState.ASSIGNED,
                team_run_id="r1",
                agent_id="a1",
                agent_version_id="",
                attempt_number=1,
            )

    def test_no_duplicate_members(self) -> None:
        members = [
            TeamMemberBinding(agent_id="a1", agent_version_id="v1"),
            TeamMemberBinding(agent_id="a1", agent_version_id="v2"),
        ]
        with pytest.raises(InvariantViolation):
            check_no_duplicate_members(members)

    def test_version_consistency_check(self) -> None:
        import hashlib
        import json
        snapshot = {"a": 1, "b": 2}
        correct_hash = hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        # Correct hash passes
        check_version_consistency(config_hash=correct_hash, config_snapshot=snapshot)
        # Wrong hash fails
        with pytest.raises(InvariantViolation):
            check_version_consistency(config_hash="wrong", config_snapshot=snapshot)

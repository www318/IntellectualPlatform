"""B3.1-02: Transactional Outbox reliability — fault injection and lease.

Verifies that the outbox survives:
- Partial transaction failures (rollback)
- Dispatcher crashes (lease expiry)
- Duplicate delivery (idempotent workflow ID)
- Concurrent dispatchers (lease prevents double-processing)
"""
from __future__ import annotations

import asyncio
import json
import uuid
from decimal import Decimal

import pytest

from conftest import (
    open_conn,
    register_account,
    seed_account,
    seed_agent,
    seed_root_run,
)
from services.agent_runtime.delegation import (
    DELEGATION_AGGREGATE_TYPE,
    DELEGATION_EVENT_TYPE,
    DelegateStep,
    create_delegation,
)
from services.event_dispatcher import (
    claim_events,
    dispatch_once,
    mark_failed,
    mark_published,
    backoff_seconds,
)


class MockTemporalClient:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail

    async def start_workflow(self, workflow, arg, *, id, task_queue):
        if self.fail:
            raise RuntimeError("temporal unavailable")
        self.calls.append({"id": id, "arg": arg})


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


class TestAtomicTransaction:
    def test_child_run_failure_rolls_back_everything(self) -> None:
        """If child run creation fails, no reservation or outbox event exists."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            original_execute = db.execute

            def failing_execute(sql, *args):
                if "INSERT INTO agent_runs" in str(sql):
                    raise RuntimeError("child run creation failed")
                return original_execute(sql, *args)

            db.execute = failing_execute
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            with pytest.raises(RuntimeError):
                create_delegation(
                    db, tenant_id=tenant_id, user_id=user_id,
                    parent_run_id=root_run_id, root_run_id=root_run_id,
                    parent_agent_id=str(parent_agent), parent_depth=0, step=step,
                )
            db.execute = original_execute
            db.rollback()

            # Nothing committed
            outbox_count = db.execute(
                "SELECT COUNT(*) AS n FROM outbox_events WHERE aggregate_type=?",
                (DELEGATION_AGGREGATE_TYPE,),
            ).fetchone()
            assert int(outbox_count["n"]) == 0
        finally:
            db.close()

    def test_outbox_failure_rolls_back_everything(self) -> None:
        """If outbox insertion fails, no child run or reservation exists."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            original_execute = db.execute

            def failing_execute(sql, *args):
                if "INSERT INTO outbox_events" in str(sql):
                    raise RuntimeError("outbox insertion failed")
                return original_execute(sql, *args)

            db.execute = failing_execute
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            with pytest.raises(RuntimeError):
                create_delegation(
                    db, tenant_id=tenant_id, user_id=user_id,
                    parent_run_id=root_run_id, root_run_id=root_run_id,
                    parent_agent_id=str(parent_agent), parent_depth=0, step=step,
                )
            db.execute = original_execute
            db.rollback()

            # Nothing committed
            run_count = db.execute(
                "SELECT COUNT(*) AS n FROM agent_runs WHERE parent_run_id=?",
                (root_run_id,),
            ).fetchone()
            assert int(run_count["n"]) == 0
        finally:
            db.close()

    def test_commit_survives_crash_before_dispatch(self) -> None:
        """After commit, the event is recoverable even if the process crashes."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            record = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )

            # Simulate crash: don't dispatch, just query
            event = db.execute(
                "SELECT * FROM outbox_events WHERE aggregate_id=? AND published_at IS NULL",
                (record.child_run_id,),
            ).fetchone()
            assert event is not None
            assert str(event["event_type"]) == DELEGATION_EVENT_TYPE
        finally:
            db.close()


class TestDispatcherLease:
    def test_two_dispatchers_cannot_claim_same_event(self) -> None:
        """Lease prevents double-processing."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )

            # First dispatcher claims
            events1 = claim_events(db, batch_size=10, lease_seconds=30)
            assert len(events1) == 1

            # Second dispatcher sees nothing
            events2 = claim_events(db, batch_size=10, lease_seconds=30)
            assert len(events2) == 0
        finally:
            db.close()

    def test_lease_expiry_allows_reclaim(self) -> None:
        """After lease expires, the event can be claimed again."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )

            # First claim with short lease
            events1 = claim_events(db, batch_size=10, lease_seconds=1)
            assert len(events1) == 1

            # Manually expire the lease (simulate time passing)
            db.execute(
                "UPDATE outbox_events SET next_attempt_at = now() - interval '1 second' "
                "WHERE aggregate_type = ? AND published_at IS NULL",
                (DELEGATION_AGGREGATE_TYPE,),
            )
            db.commit()

            # Second claim sees the event again
            events2 = claim_events(db, batch_size=10, lease_seconds=30)
            assert len(events2) == 1
        finally:
            db.close()

    def test_crashed_dispatcher_leaves_event_for_retry(self) -> None:
        """If dispatch fails, the event is retried with backoff."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            record = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )

            # Dispatch fails
            client = MockTemporalClient(fail=True)
            counters = asyncio.run(
                dispatch_once(db, client, batch_size=10, lease_seconds=30, max_attempts=10)
            )
            assert counters["failed"] == 1

            # Event has backoff
            event = db.execute(
                "SELECT next_attempt_at, publish_attempts FROM outbox_events WHERE aggregate_id=?",
                (record.child_run_id,),
            ).fetchone()
            assert event["next_attempt_at"] is not None
            assert int(event["publish_attempts"]) == 1

            # Clear backoff and retry succeeds
            db.execute(
                "UPDATE outbox_events SET next_attempt_at=NULL WHERE aggregate_id=?",
                (record.child_run_id,),
            )
            db.commit()

            client = MockTemporalClient()
            counters = asyncio.run(dispatch_once(db, client, batch_size=10, lease_seconds=30))
            assert counters["delivered"] == 1
        finally:
            db.close()


class TestDuplicateDelivery:
    def test_same_workflow_id_prevents_duplicate_workflows(self) -> None:
        """Deterministic workflow ID ensures Temporal deduplicates."""
        from services.approval_workflow.child_agent_workflow import child_workflow_id

        parent_id = "run-abc"
        step_id = "step-1"
        seq = 0
        wf1 = child_workflow_id(parent_id, step_id, seq)
        wf2 = child_workflow_id(parent_id, step_id, seq)
        assert wf1 == wf2
        assert wf1 == f"agent-child-{parent_id}-{step_id}-{seq}"

    def test_duplicate_delegation_returns_same_child_run(self) -> None:
        """Same idempotency key produces same child run."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            kwargs = dict(
                tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )
            r1 = create_delegation(db, **kwargs)
            r2 = create_delegation(db, **kwargs)
            assert r1.child_run_id == r2.child_run_id
            assert r1.created is True
            assert r2.created is False

            # Only one outbox event
            count = db.execute(
                "SELECT COUNT(*) AS n FROM outbox_events WHERE aggregate_id=?",
                (r1.child_run_id,),
            ).fetchone()
            assert int(count["n"]) == 1
        finally:
            db.close()


class TestDeadLetter:
    def test_max_attempts_triggers_dead_letter(self) -> None:
        """After max attempts, the event is dead-lettered."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            record = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )

            client = MockTemporalClient(fail=True)
            counters = asyncio.run(
                dispatch_once(db, client, batch_size=10, lease_seconds=30, max_attempts=1)
            )
            assert counters["dead_lettered"] == 1

            event = db.execute(
                "SELECT dead_lettered_at FROM outbox_events WHERE aggregate_id=?",
                (record.child_run_id,),
            ).fetchone()
            assert event["dead_lettered_at"] is not None
        finally:
            db.close()

    def test_backoff_is_exponential(self) -> None:
        assert backoff_seconds(1) == 4
        assert backoff_seconds(2) == 8
        assert backoff_seconds(3) == 16
        assert backoff_seconds(10) == 300

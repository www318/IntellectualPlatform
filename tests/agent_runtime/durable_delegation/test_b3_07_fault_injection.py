"""B3-07: Fault injection — crash points, partial failures, recovery.

Verifies that the system recovers correctly from faults at each stage of the
delegation chain:
- Crash before commit → nothing is written (atomic transaction)
- Crash after commit before dispatch → dispatcher retries
- Crash during dispatch → event is retried with backoff
- Crash during activity → operation marked UNKNOWN for reconciliation
"""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from conftest import open_conn, register_account, seed_agent, seed_root_run
from services.agent_runtime.activity_idempotency import (
    UNKNOWN,
    begin_operation,
    fail_operation,
)
from services.agent_runtime.delegation import (
    DelegateStep,
    create_delegation,
)
from services.event_dispatcher import claim_events, dispatch_once, mark_failed


class MockTemporalClient:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail

    async def start_workflow(self, workflow, arg, *, id, task_queue):
        if self.fail:
            raise RuntimeError("temporal unavailable")
        self.calls.append({"id": id})


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


class TestCrashBeforeCommit:
    def test_nothing_is_written(self) -> None:
        """If the transaction never commits, no child run or outbox event exists."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            # Simulate crash: create the delegation but roll back
            original_execute = db.execute

            def failing_execute(sql, *args):
                if "INSERT INTO outbox_events" in str(sql):
                    raise RuntimeError("crash")
                return original_execute(sql, *args)

            db.execute = failing_execute
            with pytest.raises(RuntimeError):
                create_delegation(
                    db, tenant_id=tenant_id, user_id=user_id,
                    parent_run_id=root_run_id, root_run_id=root_run_id,
                    parent_agent_id=str(parent_agent), parent_depth=0, step=step,
                )
            db.execute = original_execute
            db.rollback()

            # No child run
            count = db.execute(
                "SELECT COUNT(*) AS n FROM agent_runs WHERE parent_run_id=?",
                (root_run_id,),
            ).fetchone()
            assert int(count["n"]) == 0

            # No outbox event
            count = db.execute(
                "SELECT COUNT(*) AS n FROM outbox_events WHERE aggregate_type='agent_delegation'",
            ).fetchone()
            assert int(count["n"]) == 0
        finally:
            db.close()


class TestCrashAfterCommitBeforeDispatch:
    def test_dispatcher_picks_up_the_event(self) -> None:
        """If the process crashes after commit, the dispatcher finds the event."""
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

            # Simulate crash: don't dispatch, just leave the event pending
            events = claim_events(db, batch_size=10, lease_seconds=30)
            assert len(events) == 1
            assert events[0].payload["child_run_id"] == record.child_run_id
        finally:
            db.close()


class TestCrashDuringDispatch:
    def test_event_is_retried_with_backoff(self) -> None:
        """If dispatch fails, the event is retried with exponential backoff."""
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

            # First dispatch fails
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


class TestCrashDuringActivity:
    def test_operation_is_marked_unknown(self) -> None:
        """If an activity worker dies, the operation is marked UNKNOWN."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="fault-1", request_params={"a": 1})
            db.commit()

            # Simulate crash: operation stuck in IN_PROGRESS
            # Reconciliation marks it UNKNOWN
            from services.event_dispatcher.reconciliation import reconcile_once

            db.execute(
                "UPDATE agent_activity_operations SET updated_at = now() - interval '2 hours' "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "fault-1"),
            )
            db.commit()

            counters = reconcile_once(db, tenant_id=tenant_id)
            db.commit()

            assert counters["stuck_marked_unknown"] == 1

            row = db.execute(
                "SELECT status FROM agent_activity_operations WHERE operation_key=?",
                ("fault-1",),
            ).fetchone()
            assert str(row["status"]) == UNKNOWN
        finally:
            db.close()

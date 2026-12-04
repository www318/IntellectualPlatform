"""B3-07: End-to-end acceptance — delegation → outbox → dispatcher → workflow.

Covers the full chain: atomic delegation creation writes the outbox event,
the dispatcher claims it and starts the Temporal workflow, and the result is
recorded. Uses a mock Temporal client (real Temporal is not available in CI).
"""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from conftest import open_conn, register_account, seed_agent, seed_root_run
from services.agent_runtime.delegation import (
    DELEGATION_EVENT_TYPE,
    DelegateStep,
    create_delegation,
)
from services.event_dispatcher import claim_events, dispatch_once, mark_published


class MockTemporalClient:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def start_workflow(self, workflow, arg, *, id, task_queue):
        self.calls.append({"workflow": workflow, "arg": arg, "id": id, "task_queue": task_queue})


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


class TestEndToEnd:
    def test_delegation_to_dispatch_chain(self) -> None:
        """create_delegation → outbox event → dispatcher claims → workflow started."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            # 1. Create delegation (atomic: child run + outbox event)
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "analyze data"},
                child_sequence=0,
            )
            record = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )
            assert record.created is True

            # 2. Dispatcher claims and dispatches the event
            client = MockTemporalClient()
            counters = asyncio.run(dispatch_once(db, client, batch_size=10, lease_seconds=30))
            assert counters["delivered"] == 1
            assert len(client.calls) == 1

            # 4. Workflow ID is deterministic
            wf_id = client.calls[0]["id"]
            assert wf_id == f"agent-child-{root_run_id}-step-1-0"

            # 5. Event is marked published
            event = db.execute(
                "SELECT published_at FROM outbox_events WHERE aggregate_id=?",
                (record.child_run_id,),
            ).fetchone()
            assert event["published_at"] is not None
        finally:
            db.close()

    def test_replayed_delegation_does_not_duplicate_outbox_event(self) -> None:
        """Same idempotency key → same child run, no duplicate outbox event."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"},
                child_sequence=0,
            )
            kwargs = dict(
                tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )
            r1 = create_delegation(db, **kwargs)
            r2 = create_delegation(db, **kwargs)

            assert r1.child_run_id == r2.child_run_id

            # Only one outbox event (the second call didn't create one)
            count = db.execute(
                "SELECT COUNT(*) AS n FROM outbox_events WHERE aggregate_id=? AND aggregate_type='agent_delegation'",
                (r1.child_run_id,),
            ).fetchone()
            assert int(count["n"]) == 1
        finally:
            db.close()

    def test_dispatch_failure_leaves_event_for_retry(self) -> None:
        """If Temporal is down, the event is retried with backoff."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"},
                child_sequence=0,
            )
            record = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )

            # First dispatch fails (Temporal is down)
            class FailingClient:
                async def start_workflow(self, *args, **kwargs):
                    raise RuntimeError("temporal down")

            counters = asyncio.run(
                dispatch_once(db, FailingClient(), batch_size=10, lease_seconds=30, max_attempts=10)
            )
            assert counters["failed"] == 1
            assert counters["dead_lettered"] == 0

            # Event is still pending (with backoff)
            event = db.execute(
                "SELECT published_at, dead_lettered_at, publish_attempts "
                "FROM outbox_events WHERE aggregate_id=?",
                (record.child_run_id,),
            ).fetchone()
            assert event["published_at"] is None
            assert event["dead_lettered_at"] is None
            assert int(event["publish_attempts"]) == 1

            # Second dispatch succeeds
            client = MockTemporalClient()
            # Clear the backoff so the event is claimable
            db.execute(
                "UPDATE outbox_events SET next_attempt_at=NULL WHERE aggregate_id=?",
                (record.child_run_id,),
            )
            db.commit()

            counters = asyncio.run(dispatch_once(db, client, batch_size=10, lease_seconds=30))
            assert counters["delivered"] == 1
        finally:
            db.close()

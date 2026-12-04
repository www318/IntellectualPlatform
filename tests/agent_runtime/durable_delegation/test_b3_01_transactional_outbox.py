"""B3-01: Transactional Outbox — atomic delegation + dispatcher tests.

Verifies that child run creation, budget reservation and outbox event commit
in one transaction, and that the dispatcher claims / starts / acknowledges
events with the same lease + backoff + dead-letter contract as the relay.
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
    DelegationRecord,
    create_delegation,
)
from services.event_dispatcher import (
    DelegationEvent,
    backoff_seconds,
    claim_events,
    dispatch_once,
    mark_failed,
    mark_published,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


def _make_step(step_id: str = "step-1", target: str = "target-agent", seq: int = 0) -> DelegateStep:
    return DelegateStep.from_arguments(
        step_id,
        {"target_agent_id": target, "task": "do something useful"},
        child_sequence=seq,
    )


def _count_outbox(db, tenant_id: str, child_run_id: str | None = None) -> int:
    if child_run_id:
        row = db.execute(
            "SELECT COUNT(*) AS n FROM outbox_events WHERE tenant_id=? AND aggregate_id=?",
            (tenant_id, child_run_id),
        ).fetchone()
    else:
        row = db.execute(
            "SELECT COUNT(*) AS n FROM outbox_events WHERE tenant_id=? AND aggregate_type=?",
            (tenant_id, DELEGATION_AGGREGATE_TYPE),
        ).fetchone()
    return int(row["n"])


def _get_outbox(db, tenant_id: str, child_run_id: str):
    return db.execute(
        "SELECT * FROM outbox_events WHERE tenant_id=? AND aggregate_id=?",
        (tenant_id, child_run_id),
    ).fetchone()


class MockTemporalClient:
    """Records start_workflow calls; can be told to raise."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail

    async def start_workflow(self, workflow, arg, *, id, task_queue):
        if self.fail:
            raise RuntimeError("temporal unavailable")
        self.calls.append({"workflow": workflow, "arg": arg, "id": id, "task_queue": task_queue})


# ---------------------------------------------------------------------------
# create_delegation: atomicity
# ---------------------------------------------------------------------------

class TestCreateDelegationAtomicity:
    def test_creates_child_run_budget_and_outbox_in_one_transaction(self) -> None:
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=10_000, cost_limit_usd="10.00",
            )
            step = _make_step(target=str(target_agent))
            record = create_delegation(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                parent_run_id=root_run_id,
                root_run_id=root_run_id,
                parent_agent_id=str(parent_agent),
                parent_depth=0,
                step=step,
                budget_account_id=account_id,
                budget_tokens=100,
                budget_cost_usd=Decimal("0.05"),
            )

            assert isinstance(record, DelegationRecord)
            assert record.created is True
            assert record.reservation is not None

            # child run exists
            row = db.execute(
                "SELECT status FROM agent_runs WHERE id=?", (record.child_run_id,)
            ).fetchone()
            assert row is not None and str(row["status"]) == "queued"

            # outbox event exists with correct shape
            event = _get_outbox(db, tenant_id, record.child_run_id)
            assert event is not None
            assert str(event["event_type"]) == DELEGATION_EVENT_TYPE
            assert str(event["aggregate_type"]) == DELEGATION_AGGREGATE_TYPE
            assert event["published_at"] is None
            payload = json.loads(event["payload"])
            assert payload["child_run_id"] == record.child_run_id
            assert payload["parent_run_id"] == root_run_id
            assert payload["delegation_step_id"] == "step-1"

            # budget reservation exists
            res = db.execute(
                "SELECT status FROM delegation_budget_reservations WHERE id=?",
                (record.reservation.id,),
            ).fetchone()
            assert res is not None and str(res["status"]) == "RESERVED"
        finally:
            db.close()

    def test_rollback_leaves_nothing_when_outbox_insert_fails(self, monkeypatch) -> None:
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            original_execute = db.execute

            def failing_execute(sql, *args):
                if "INSERT INTO outbox_events" in str(sql):
                    raise RuntimeError("simulated outbox failure")
                return original_execute(sql, *args)

            monkeypatch.setattr(db, "execute", failing_execute)

            step = _make_step(target=str(target_agent))
            with pytest.raises(RuntimeError, match="simulated outbox failure"):
                create_delegation(
                    db,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    parent_run_id=root_run_id,
                    root_run_id=root_run_id,
                    parent_agent_id=str(parent_agent),
                    parent_depth=0,
                    step=step,
                )

            monkeypatch.setattr(db, "execute", original_execute)
            db.rollback()
            # No outbox event committed
            assert _count_outbox(db, tenant_id) == 0
            # No child run committed
            row = db.execute(
                "SELECT COUNT(*) AS n FROM agent_runs WHERE tenant_id=? AND parent_run_id=?",
                (tenant_id, root_run_id),
            ).fetchone()
            assert int(row["n"]) == 0
        finally:
            db.close()

    def test_idempotent_same_key_returns_same_child_run(self) -> None:
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = _make_step(target=str(target_agent))
            kwargs = dict(
                tenant_id=tenant_id,
                user_id=user_id,
                parent_run_id=root_run_id,
                root_run_id=root_run_id,
                parent_agent_id=str(parent_agent),
                parent_depth=0,
                step=step,
            )
            r1 = create_delegation(db, **kwargs)
            r2 = create_delegation(db, **kwargs)

            assert r1.child_run_id == r2.child_run_id
            assert r1.created is True
            assert r2.created is False
        finally:
            db.close()


# ---------------------------------------------------------------------------
# Dispatcher: claim / publish / fail / dead-letter
# ---------------------------------------------------------------------------

class TestDispatcher:
    def _seed_event(self, db, tenant_id: str) -> str:
        event_id = str(uuid.uuid4())
        cid = str(uuid.uuid4())
        payload = json.dumps({
            "parent_run_id": str(uuid.uuid4()),
            "root_run_id": str(uuid.uuid4()),
            "child_run_id": cid,
            "delegation_step_id": "step-1",
            "child_sequence": 0,
            "target_agent_id": "target-agent",
            "tenant_id": tenant_id,
            "user_id": "user-1",
            "task": "do it",
            "depth": 1,
            "knowledge_base_id": "",
        })
        db.execute(
            "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
            "VALUES(?,?,?,?,?,?::jsonb)",
            (event_id, tenant_id, DELEGATION_AGGREGATE_TYPE, cid, DELEGATION_EVENT_TYPE, payload),
        )
        db.commit()
        return event_id

    def test_claim_leases_events(self) -> None:
        db, tenant_id, *_ = _setup()
        try:
            event_id = self._seed_event(db, tenant_id)
            events = claim_events(db, batch_size=10, lease_seconds=30)
            assert len(events) == 1
            assert events[0].id == event_id
            assert events[0].attempts == 0

            # Second claim sees nothing (lease is held)
            events2 = claim_events(db, batch_size=10, lease_seconds=30)
            assert len(events2) == 0
        finally:
            db.close()

    def test_mark_published_clears_event(self) -> None:
        db, tenant_id, *_ = _setup()
        try:
            event_id = self._seed_event(db, tenant_id)
            claim_events(db, batch_size=1, lease_seconds=30)
            mark_published(db, event_id)

            row = db.execute(
                "SELECT published_at FROM outbox_events WHERE id=?", (event_id,)
            ).fetchone()
            assert row["published_at"] is not None
        finally:
            db.close()

    def test_mark_failed_sets_backoff(self) -> None:
        db, tenant_id, *_ = _setup()
        try:
            event_id = self._seed_event(db, tenant_id)
            claim_events(db, batch_size=1, lease_seconds=30)
            mark_failed(db, event_id, "boom", retry_after_seconds=4)

            row = db.execute(
                "SELECT publish_attempts, next_attempt_at, dead_lettered_at "
                "FROM outbox_events WHERE id=?", (event_id,)
            ).fetchone()
            assert int(row["publish_attempts"]) == 1
            assert row["next_attempt_at"] is not None
            assert row["dead_lettered_at"] is None
        finally:
            db.close()

    def test_mark_failed_without_retry_dead_letters(self) -> None:
        db, tenant_id, *_ = _setup()
        try:
            event_id = self._seed_event(db, tenant_id)
            claim_events(db, batch_size=1, lease_seconds=30)
            mark_failed(db, event_id, "fatal", retry_after_seconds=None)

            row = db.execute(
                "SELECT dead_lettered_at FROM outbox_events WHERE id=?", (event_id,)
            ).fetchone()
            assert row["dead_lettered_at"] is not None
        finally:
            db.close()

    def test_dispatch_once_delivers_and_marks_published(self) -> None:
        db, tenant_id, *_ = _setup()
        try:
            self._seed_event(db, tenant_id)
            client = MockTemporalClient()
            counters = asyncio.run(
                dispatch_once(db, client, batch_size=10, lease_seconds=30)
            )
            assert counters["delivered"] == 1
            assert counters["failed"] == 0
            assert len(client.calls) == 1
            assert client.calls[0]["id"].startswith("agent-child-")
        finally:
            db.close()

    def test_dispatch_once_failure_backs_off(self) -> None:
        db, tenant_id, *_ = _setup()
        try:
            self._seed_event(db, tenant_id)
            client = MockTemporalClient(fail=True)
            counters = asyncio.run(
                dispatch_once(db, client, batch_size=10, lease_seconds=30, max_attempts=10)
            )
            assert counters["delivered"] == 0
            assert counters["failed"] == 1
            assert counters["dead_lettered"] == 0

            row = db.execute(
                "SELECT publish_attempts, dead_lettered_at FROM outbox_events LIMIT 1"
            ).fetchone()
            assert int(row["publish_attempts"]) == 1
            assert row["dead_lettered_at"] is None
        finally:
            db.close()

    def test_dispatch_once_dead_letters_after_max_attempts(self) -> None:
        db, tenant_id, *_ = _setup()
        try:
            event_id = self._seed_event(db, tenant_id)
            client = MockTemporalClient(fail=True)
            counters = asyncio.run(
                dispatch_once(db, client, batch_size=10, lease_seconds=30, max_attempts=1)
            )
            assert counters["dead_lettered"] == 1

            row = db.execute(
                "SELECT dead_lettered_at FROM outbox_events WHERE id=?", (event_id,)
            ).fetchone()
            assert row["dead_lettered_at"] is not None
        finally:
            db.close()

    def test_deterministic_workflow_id(self) -> None:
        from services.approval_workflow.child_agent_workflow import child_workflow_id

        parent_id = "run-abc"
        step_id = "step-1"
        seq = 0
        expected = f"agent-child-{parent_id}-{step_id}-{seq}"
        assert child_workflow_id(parent_id, step_id, seq) == expected

        # Same key from two events produces the same workflow id
        wf1 = child_workflow_id(parent_id, step_id, seq)
        wf2 = child_workflow_id(parent_id, step_id, seq)
        assert wf1 == wf2


# ---------------------------------------------------------------------------
# Backoff
# ---------------------------------------------------------------------------

class TestBackoff:
    def test_backoff_is_exponential_and_capped(self):
        assert backoff_seconds(1) == 4
        assert backoff_seconds(2) == 8
        assert backoff_seconds(3) == 16
        assert backoff_seconds(10) == 300  # capped

"""B3-06: Recovery & reconciliation — dead letters, stuck operations.

Verifies that:
- Dead-lettered outbox events are reported (not silently dropped).
- Dead-lettered events can be requeued by an operator.
- Stuck IN_PROGRESS activity operations are marked UNKNOWN.
- Reconciliation is idempotent.
"""
from __future__ import annotations

import json
import uuid

import pytest

from conftest import open_conn, register_account
from services.agent_runtime.activity_idempotency import (
    IN_PROGRESS,
    UNKNOWN,
    begin_operation,
)
from services.event_dispatcher.reconciliation import (
    mark_stuck_operation_unknown,
    reconcile_once,
    requeue_dead_lettered_event,
    scan_dead_lettered_events,
    scan_stuck_operations,
)


def _setup():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    db = open_conn(tenant_id)
    return db, tenant_id


class TestDeadLetteredEvents:
    def _seed_dead_letter(self, db, tenant_id: str) -> str:
        event_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload,"
            "publish_attempts,last_error,dead_lettered_at) "
            "VALUES(?,?,?,?,?,?::jsonb,10,'exhausted',now())",
            (event_id, tenant_id, "test", str(uuid.uuid4()), "test.event", "{}"),
        )
        db.commit()
        return event_id

    def test_scan_finds_dead_lettered_events(self) -> None:
        db, tenant_id = _setup()
        try:
            event_id = self._seed_dead_letter(db, tenant_id)
            events = scan_dead_lettered_events(db, tenant_id=tenant_id)
            assert len(events) == 1
            assert events[0]["id"] == event_id
        finally:
            db.close()

    def test_requeue_clears_dead_letter_flag(self) -> None:
        db, tenant_id = _setup()
        try:
            event_id = self._seed_dead_letter(db, tenant_id)
            assert requeue_dead_lettered_event(db, event_id, tenant_id=tenant_id) is True
            db.commit()

            row = db.execute(
                "SELECT dead_lettered_at, publish_attempts FROM outbox_events WHERE id=?",
                (event_id,),
            ).fetchone()
            assert row["dead_lettered_at"] is None
            assert int(row["publish_attempts"]) == 0
        finally:
            db.close()

    def test_requeue_is_idempotent(self) -> None:
        db, tenant_id = _setup()
        try:
            event_id = self._seed_dead_letter(db, tenant_id)
            assert requeue_dead_lettered_event(db, event_id, tenant_id=tenant_id) is True
            db.commit()
            # Second requeue returns False (already requeued)
            assert requeue_dead_lettered_event(db, event_id, tenant_id=tenant_id) is False
        finally:
            db.close()


class TestStuckOperations:
    def test_stuck_operation_is_marked_unknown(self) -> None:
        db, tenant_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="stuck-1", request_params={"a": 1})
            db.commit()

            # Simulate stuck by setting updated_at far in the past
            db.execute(
                "UPDATE agent_activity_operations SET updated_at = now() - interval '2 hours' "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "stuck-1"),
            )
            db.commit()

            stuck = scan_stuck_operations(db, tenant_id=tenant_id, threshold_minutes=30)
            assert len(stuck) == 1

            assert mark_stuck_operation_unknown(db, str(stuck[0]["id"]), tenant_id=tenant_id) is True
            db.commit()

            row = db.execute(
                "SELECT status FROM agent_activity_operations WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "stuck-1"),
            ).fetchone()
            assert str(row["status"]) == UNKNOWN
        finally:
            db.close()

    def test_fresh_operation_is_not_stuck(self) -> None:
        db, tenant_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="fresh-1", request_params={"a": 1})
            db.commit()

            stuck = scan_stuck_operations(db, tenant_id=tenant_id, threshold_minutes=30)
            assert len(stuck) == 0
        finally:
            db.close()


class TestReconcileOnce:
    def test_reports_dead_letters_and_marks_stuck(self) -> None:
        db, tenant_id = _setup()
        try:
            # Seed a dead-lettered event
            event_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload,"
                "publish_attempts,last_error,dead_lettered_at) "
                "VALUES(?,?,?,?,?,?::jsonb,10,'exhausted',now())",
                (event_id, tenant_id, "test", str(uuid.uuid4()), "test.event", "{}"),
            )
            # Seed a stuck operation
            begin_operation(db, tenant_id=tenant_id, operation_key="stuck-2", request_params={"a": 1})
            db.execute(
                "UPDATE agent_activity_operations SET updated_at = now() - interval '2 hours' "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "stuck-2"),
            )
            db.commit()

            counters = reconcile_once(db, tenant_id=tenant_id)
            db.commit()

            assert counters["dead_lettered_reported"] == 1
            assert counters["stuck_marked_unknown"] == 1
        finally:
            db.close()

    def test_reconcile_is_idempotent(self) -> None:
        db, tenant_id = _setup()
        try:
            # Seed a stuck operation
            begin_operation(db, tenant_id=tenant_id, operation_key="stuck-3", request_params={"a": 1})
            db.execute(
                "UPDATE agent_activity_operations SET updated_at = now() - interval '2 hours' "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "stuck-3"),
            )
            db.commit()

            counters1 = reconcile_once(db, tenant_id=tenant_id)
            db.commit()
            counters2 = reconcile_once(db, tenant_id=tenant_id)
            db.commit()

            assert counters1["stuck_marked_unknown"] == 1
            assert counters2["stuck_marked_unknown"] == 0  # already marked
        finally:
            db.close()

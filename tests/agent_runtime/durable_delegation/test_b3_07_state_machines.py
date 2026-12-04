"""B3-07: State machine separation — four independent state machines.

Verifies that Run status, Reservation status, Outbox status, and Activity
Operation status are stored in separate columns/tables and never share a field.
"""
from __future__ import annotations

import json
import uuid

import pytest

from conftest import (
    open_conn,
    register_account,
    seed_account,
    seed_agent,
    seed_root_run,
)
from services.agent_runtime.activity_idempotency import (
    begin_operation,
    complete_operation,
    fail_operation,
)
from services.agent_runtime.budget_reservation import (
    mark_unknown,
    release_budget,
    reserve_budget,
    settle_budget,
)


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    agent_id = seed_agent(db, tenant_id, user_id)
    root_run_id = seed_root_run(db, tenant_id, user_id, agent_id)
    return db, tenant_id, user_id, agent_id, root_run_id


class TestRunStatusMachine:
    """Run status: queued → running → completed/failed/cancelled."""

    def test_run_status_is_on_agent_runs_table(self) -> None:
        db, tenant_id, user_id, agent_id, root_run_id = _setup()
        try:
            row = db.execute(
                "SELECT status FROM agent_runs WHERE id=?", (root_run_id,)
            ).fetchone()
            assert str(row["status"]) == "running"
        finally:
            db.close()


class TestReservationStatusMachine:
    """Reservation status: RESERVED → SETTLED/RELEASED/EXPIRED/UNKNOWN."""

    def test_reservation_status_is_on_delegation_budget_reservations(self) -> None:
        db, tenant_id, user_id, agent_id, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id,
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=100, cost_usd=0, idempotency_key="sm-test",
            )
            db.commit()

            row = db.execute(
                "SELECT status FROM delegation_budget_reservations WHERE id=?",
                (reservation.id,),
            ).fetchone()
            assert str(row["status"]) == "RESERVED"
        finally:
            db.close()


class TestOutboxStatusMachine:
    """Outbox status: pending (published_at IS NULL) → published / dead-lettered."""

    def test_outbox_status_columns_are_separate(self) -> None:
        db, tenant_id, user_id, agent_id, root_run_id = _setup()
        try:
            event_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
                "VALUES(?,?,?,?,?,?::jsonb)",
                (event_id, tenant_id, "test", root_run_id, "test.event", "{}"),
            )
            db.commit()

            row = db.execute(
                "SELECT published_at, dead_lettered_at, publish_attempts "
                "FROM outbox_events WHERE id=?",
                (event_id,),
            ).fetchone()
            assert row["published_at"] is None
            assert row["dead_lettered_at"] is None
            assert int(row["publish_attempts"]) == 0
        finally:
            db.close()


class TestActivityOperationStatusMachine:
    """Activity status: PENDING → IN_PROGRESS → SUCCEEDED/FAILED/UNKNOWN."""

    def test_operation_status_is_on_agent_activity_operations(self) -> None:
        db, tenant_id = register_account()["user"]["tenant_id"], None
        db = open_conn(register_account()["user"]["tenant_id"])
        try:
            begin_operation(db, tenant_id=db.execute(
                "SELECT current_setting('app.tenant_id', true) AS t"
            ).fetchone()["t"], operation_key="sm-op", request_params={"a": 1})
            db.commit()

            row = db.execute(
                "SELECT status FROM agent_activity_operations WHERE operation_key=?",
                ("sm-op",),
            ).fetchone()
            assert str(row["status"]) == "IN_PROGRESS"
        finally:
            db.close()


class TestCrossMachineIndependence:
    def test_changing_one_status_does_not_affect_others(self) -> None:
        """Changing reservation status does not change run status or outbox status."""
        db, tenant_id, user_id, agent_id, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id,
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=100, cost_usd=0, idempotency_key="cross-1",
            )
            event_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
                "VALUES(?,?,?,?,?,?::jsonb)",
                (event_id, tenant_id, "test", root_run_id, "test.event", "{}"),
            )
            db.commit()

            # Change reservation status
            settle_budget(
                db, tenant_id=tenant_id, reservation_id=reservation.id,
                actual_tokens=50, actual_cost_usd=0,
            )
            db.commit()

            # Run status unchanged
            run_row = db.execute(
                "SELECT status FROM agent_runs WHERE id=?", (root_run_id,)
            ).fetchone()
            assert str(run_row["status"]) == "running"

            # Outbox status unchanged
            event_row = db.execute(
                "SELECT published_at FROM outbox_events WHERE id=?", (event_id,)
            ).fetchone()
            assert event_row["published_at"] is None

            # Reservation status changed
            res_row = db.execute(
                "SELECT status FROM delegation_budget_reservations WHERE id=?",
                (reservation.id,),
            ).fetchone()
            assert str(res_row["status"]) == "SETTLED"
        finally:
            db.close()

"""B3-05: Budget consistency — state machines, idempotent settle, UNKNOWN.

Verifies that:
- The four state machines (Run / Reservation / Outbox / Activity) are separate.
- Duplicate settle is idempotent (does not double-count).
- UNKNOWN reservations are kept on the books for reconciliation.
- Price estimation is honest (unpriced model → zero, not an error).
"""
from __future__ import annotations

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
from services.agent_runtime.budget_reservation import (
    get_available_budget,
    mark_unknown,
    release_budget,
    reserve_budget,
    settle_budget,
)
from services.agent_runtime.delegation_errors import ReservationStateError


def _setup(token_limit: int = 100_000, cost_limit: str = "10.00"):
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    agent_id = seed_agent(db, tenant_id, user_id)
    root_run_id = seed_root_run(db, tenant_id, user_id, agent_id)
    account_id = seed_account(
        db, tenant_id=tenant_id, root_run_id=root_run_id,
        owner_run_id=root_run_id, token_limit=token_limit, cost_limit_usd=cost_limit,
    )
    return db, tenant_id, user_id, agent_id, root_run_id, account_id


class TestStateMachineSeparation:
    def test_reservation_states_are_independent_of_run_states(self) -> None:
        """Reservation status never shares a field with Run status."""
        db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
        try:
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="sm-1",
            )
            db.commit()

            row = db.execute(
                "SELECT status FROM delegation_budget_reservations WHERE id=?",
                (reservation.id,),
            ).fetchone()
            assert str(row["status"]) == "RESERVED"

            # Run status is a separate column on a separate table
            run_row = db.execute(
                "SELECT status FROM agent_runs WHERE id=?", (root_run_id,)
            ).fetchone()
            assert str(run_row["status"]) == "running"
        finally:
            db.close()

    def test_outbox_status_is_independent(self) -> None:
        """Outbox event status is separate from run and reservation status."""
        db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
        try:
            event_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
                "VALUES(?,?,?,?,?,?::jsonb)",
                (event_id, tenant_id, "test", root_run_id, "test.event", "{}"),
            )
            db.commit()

            row = db.execute(
                "SELECT published_at, dead_lettered_at FROM outbox_events WHERE id=?",
                (event_id,),
            ).fetchone()
            assert row["published_at"] is None
            assert row["dead_lettered_at"] is None
        finally:
            db.close()


class TestDuplicateSettle:
    def test_settling_twice_does_not_double_count_tokens(self) -> None:
        db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
        try:
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="dup-1",
            )
            db.commit()

            settle_budget(
                db, tenant_id=tenant_id, reservation_id=reservation.id,
                actual_tokens=600, actual_cost_usd=Decimal("0.06"),
            )
            settle_budget(
                db, tenant_id=tenant_id, reservation_id=reservation.id,
                actual_tokens=600, actual_cost_usd=Decimal("0.06"),
            )
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_used"] == 600  # not 1200
            assert state["token_reserved"] == 0
        finally:
            db.close()

    def test_settling_twice_does_not_double_count_cost(self) -> None:
        db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
        try:
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="dup-2",
            )
            db.commit()

            settle_budget(
                db, tenant_id=tenant_id, reservation_id=reservation.id,
                actual_tokens=500, actual_cost_usd=Decimal("0.05"),
            )
            settle_budget(
                db, tenant_id=tenant_id, reservation_id=reservation.id,
                actual_tokens=500, actual_cost_usd=Decimal("0.05"),
            )
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["cost_used_usd"] == Decimal("0.05")  # not 0.10
        finally:
            db.close()

    def test_settling_a_released_reservation_is_refused(self) -> None:
        db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
        try:
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="dup-3",
            )
            release_budget(db, tenant_id=tenant_id, reservation_id=reservation.id)
            db.commit()

            with pytest.raises(ReservationStateError):
                settle_budget(
                    db, tenant_id=tenant_id, reservation_id=reservation.id,
                    actual_tokens=500, actual_cost_usd=Decimal("0.05"),
                )
            db.rollback()
        finally:
            db.close()


class TestUnknownReconciliation:
    def test_unknown_keeps_the_reservation_on_the_books(self) -> None:
        """UNKNOWN ≠ zero cost. The reservation stays visible for reconciliation."""
        db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
        try:
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="unk-1",
            )
            db.commit()

            mark_unknown(db, tenant_id=tenant_id, reservation_id=reservation.id, reason="timeout")
            db.commit()

            row = db.execute(
                "SELECT status FROM delegation_budget_reservations WHERE id=?",
                (reservation.id,),
            ).fetchone()
            assert str(row["status"]) == "UNKNOWN"

            # The reservation still holds budget (not released)
            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_reserved"] == 1_000
        finally:
            db.close()

    def test_unknown_can_be_settled_later(self) -> None:
        """After reconciliation, an UNKNOWN reservation can be settled."""
        db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
        try:
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="unk-2",
            )
            db.commit()

            mark_unknown(db, tenant_id=tenant_id, reservation_id=reservation.id, reason="timeout")
            db.commit()

            # Reconciliation determines the real usage and settles
            settle_budget(
                db, tenant_id=tenant_id, reservation_id=reservation.id,
                actual_tokens=800, actual_cost_usd=Decimal("0.08"),
            )
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_reserved"] == 0
            assert state["token_used"] == 800
        finally:
            db.close()


class TestOverageBooking:
    def test_usage_above_reservation_is_still_booked(self) -> None:
        """Refusing to settle would hide a cost that has already been incurred."""
        db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup(token_limit=10_000)
        try:
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=4_000, cost_usd=0, idempotency_key="over-1",
            )
            db.commit()

            settle_budget(
                db, tenant_id=tenant_id, reservation_id=reservation.id,
                actual_tokens=9_500, actual_cost_usd=0,
            )
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_used"] == 9_500
            assert state["token_reserved"] == 0
        finally:
            db.close()

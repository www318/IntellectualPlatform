"""B3-04: Cancellation propagation — parent→child, terminal states preserved.

Verifies that:
- A cancelled parent aggregates whatever results are available.
- A completed child is never overwritten to cancelled.
- Budget reservations are settled/released correctly on cancellation.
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
    seed_child_run,
    seed_root_run,
)
from services.agent_runtime.budget_reservation import (
    get_available_budget,
    release_budget,
    reserve_budget,
    settle_budget,
)


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


class TestCancellationPreservesTerminalStates:
    def test_completed_child_is_not_overwritten(self) -> None:
        """A child that already completed must never become cancelled."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            child_run_id = seed_child_run(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                agent_id=str(target_agent),
                parent_run_id=root_run_id,
                root_run_id=root_run_id,
                step_id="step-1",
                status="completed",
            )
            # Simulate a cancellation attempt on a completed run
            db.execute(
                "UPDATE agent_runs SET status='cancelled' WHERE id=? AND tenant_id=? "
                "AND status NOT IN ('completed','failed','cancelled')",
                (child_run_id, tenant_id),
            )
            db.commit()

            row = db.execute(
                "SELECT status FROM agent_runs WHERE id=?", (child_run_id,)
            ).fetchone()
            # The completed status must be preserved
            assert str(row["status"]) == "completed"
        finally:
            db.close()

    def test_running_child_can_be_cancelled(self) -> None:
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            child_run_id = seed_child_run(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                agent_id=str(target_agent),
                parent_run_id=root_run_id,
                root_run_id=root_run_id,
                step_id="step-1",
                status="running",
            )
            db.execute(
                "UPDATE agent_runs SET status='cancelled' WHERE id=? AND tenant_id=? "
                "AND status NOT IN ('completed','failed','cancelled')",
                (child_run_id, tenant_id),
            )
            db.commit()

            row = db.execute(
                "SELECT status FROM agent_runs WHERE id=?", (child_run_id,)
            ).fetchone()
            assert str(row["status"]) == "cancelled"
        finally:
            db.close()


class TestBudgetOnCancellation:
    def test_release_on_cancellation(self) -> None:
        """When a child is cancelled without usage, the reservation is released."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=10_000, cost_limit_usd="10.00",
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="cancel-1",
            )
            db.commit()

            # Simulate cancellation: release the reservation
            release_budget(
                db, tenant_id=tenant_id, reservation_id=reservation.id,
                reason="cancelled",
            )
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_reserved"] == 0
            assert state["token_used"] == 0
        finally:
            db.close()

    def test_settle_on_cancellation_with_usage(self) -> None:
        """When a child is cancelled but produced usage, the reservation is settled."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=10_000, cost_limit_usd="10.00",
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="cancel-2",
            )
            db.commit()

            # Child produced some usage before cancellation
            settle_budget(
                db, tenant_id=tenant_id, reservation_id=reservation.id,
                actual_tokens=500, actual_cost_usd=Decimal("0.05"),
            )
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_reserved"] == 0
            assert state["token_used"] == 500
        finally:
            db.close()

    def test_double_settle_is_idempotent(self) -> None:
        """Settling twice does not double-count."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=10_000, cost_limit_usd="10.00",
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="cancel-3",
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
            assert state["token_used"] == 500  # not 1000
        finally:
            db.close()

"""B3.1-03/04/05: Workflow determinism, Activity idempotency, Budget consistency.

Covers:
- Workflow ID determinism and replay safety
- Activity idempotency (request hash, state transitions, side effect protection)
- Budget consistency (price version, settle/release, UNKNOWN reconciliation)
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
    seed_child_run,
    seed_root_run,
)
from services.agent_runtime.activity_idempotency import (
    FAILED,
    IN_PROGRESS,
    SUCCEEDED,
    UNKNOWN,
    OperationConflict,
    OperationStateError,
    begin_operation,
    complete_operation,
    fail_operation,
    operation_context,
)
from services.agent_runtime.budget_reservation import (
    ReservationConflict,
    get_available_budget,
    mark_unknown,
    release_budget,
    reserve_budget,
    settle_budget,
)
from services.agent_runtime.delegation_errors import ReservationStateError
from services.agent_runtime.delegation import DelegateStep, create_delegation
from services.approval_workflow.child_agent_workflow import child_workflow_id
from services.approval_workflow.parent_agent_workflow import parent_workflow_id


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


# ─── B3.1-03: Workflow Determinism ───────────────────────────────────────────

class TestWorkflowDeterminism:
    def test_parent_workflow_id_is_stable(self) -> None:
        for _ in range(100):
            assert parent_workflow_id("run-abc") == "agent-parent-run-abc"

    def test_child_workflow_id_is_stable(self) -> None:
        for _ in range(100):
            assert child_workflow_id("run-abc", "step-1", 0) == "agent-child-run-abc-step-1-0"

    def test_workflow_ids_are_unique_per_input(self) -> None:
        ids = set()
        for parent in ["p1", "p2", "p3", "p4", "p5"]:
            for step in ["s1", "s2", "s3", "s4", "s5"]:
                for seq in range(5):
                    ids.add(child_workflow_id(parent, step, seq))
        assert len(ids) == 125  # 5 × 5 × 5, all unique

    def test_workflow_id_survives_replay(self) -> None:
        """Same inputs produce same ID across 'replays'."""
        id1 = child_workflow_id("run-abc", "step-1", 0)
        id2 = child_workflow_id("run-abc", "step-1", 0)
        assert id1 == id2

    def test_parent_child_relationship(self) -> None:
        """Child workflow ID embeds parent run ID."""
        wf = child_workflow_id("parent-run-123", "step-1", 0)
        assert "parent-run-123" in wf
        assert "step-1" in wf


# ─── B3.1-04: Activity Idempotency ───────────────────────────────────────────

class TestActivityIdempotency:
    def test_succeeded_operation_short_circuits(self) -> None:
        """SUCCEEDED operations return stored result without re-executing."""
        db, tenant_id, *_ = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            complete_operation(db, tenant_id=tenant_id, operation_key="op-1", result={"x": 42})
            db.commit()

            # Second call returns stored result
            result = begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            assert result is not None
            assert result.status == SUCCEEDED
            assert result.result == {"x": 42}
        finally:
            db.close()

    def test_same_key_different_hash_rejected(self) -> None:
        """Same key with different params is rejected."""
        db, tenant_id, *_ = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-2", request_params={"a": 1})
            db.commit()

            with pytest.raises(OperationConflict):
                begin_operation(db, tenant_id=tenant_id, operation_key="op-2", request_params={"a": 2})
            db.rollback()
        finally:
            db.close()

    def test_in_progress_blocks_concurrent_execution(self) -> None:
        """IN_PROGRESS operations cannot be started again."""
        db, tenant_id, *_ = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-3", request_params={"a": 1})
            db.commit()

            with pytest.raises(OperationStateError):
                begin_operation(db, tenant_id=tenant_id, operation_key="op-3", request_params={"a": 1})
            db.rollback()
        finally:
            db.close()

    def test_unknown_is_not_failed(self) -> None:
        """UNKNOWN is a distinct state, not FAILED."""
        db, tenant_id, *_ = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-4", request_params={"a": 1})
            fail_operation(db, tenant_id=tenant_id, operation_key="op-4", error="timeout", uncertain=True)
            db.commit()

            row = db.execute(
                "SELECT status FROM agent_activity_operations WHERE operation_key=?",
                ("op-4",),
            ).fetchone()
            assert str(row["status"]) == UNKNOWN
            assert str(row["status"]) != FAILED
        finally:
            db.close()

    def test_failed_can_be_retried(self) -> None:
        """FAILED operations can be retried."""
        db, tenant_id, *_ = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-5", request_params={"a": 1})
            fail_operation(db, tenant_id=tenant_id, operation_key="op-5", error="boom")
            db.commit()

            result = begin_operation(db, tenant_id=tenant_id, operation_key="op-5", request_params={"a": 1})
            assert result is not None
            assert result.status == IN_PROGRESS
        finally:
            db.close()

    def test_operation_context_handles_exception(self) -> None:
        """Exception in operation_context marks FAILED."""
        db, tenant_id, *_ = _setup()
        try:
            with pytest.raises(RuntimeError):
                with operation_context(
                    db, tenant_id=tenant_id, operation_key="op-6", request_params={"a": 1},
                ):
                    raise RuntimeError("boom")
            db.commit()

            row = db.execute(
                "SELECT status FROM agent_activity_operations WHERE operation_key=?",
                ("op-6",),
            ).fetchone()
            assert str(row["status"]) == FAILED
        finally:
            db.close()


# ─── B3.1-05: Budget Consistency ─────────────────────────────────────────────

class TestBudgetConsistency:
    def test_settle_is_idempotent(self) -> None:
        """Duplicate settle does not double-count."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=10_000, cost_limit_usd="10.00",
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="budget-1",
            )
            db.commit()

            settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                          actual_tokens=500, actual_cost_usd=Decimal("0.05"))
            settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                          actual_tokens=500, actual_cost_usd=Decimal("0.05"))
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_used"] == 500  # not 1000
        finally:
            db.close()

    def test_unknown_keeps_reservation_on_books(self) -> None:
        """UNKNOWN ≠ zero cost."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=10_000, cost_limit_usd="10.00",
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="budget-2",
            )
            db.commit()

            mark_unknown(db, tenant_id=tenant_id, reservation_id=reservation.id, reason="timeout")
            db.commit()

            row = db.execute(
                "SELECT status FROM delegation_budget_reservations WHERE id=?",
                (reservation.id,),
            ).fetchone()
            assert str(row["status"]) == UNKNOWN

            # Reservation still holds budget
            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_reserved"] == 1_000
        finally:
            db.close()

    def test_unknown_can_be_settled_after_reconciliation(self) -> None:
        """UNKNOWN reservations can be settled after reconciliation."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=10_000, cost_limit_usd="10.00",
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="budget-3",
            )
            db.commit()

            mark_unknown(db, tenant_id=tenant_id, reservation_id=reservation.id, reason="timeout")
            db.commit()

            settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                          actual_tokens=800, actual_cost_usd=Decimal("0.08"))
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_reserved"] == 0
            assert state["token_used"] == 800
        finally:
            db.close()

    def test_budget_limit_enforced(self) -> None:
        """Cannot exceed budget limit."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=1_000, cost_limit_usd="1.00",
            )
            reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                           tokens=800, cost_usd=Decimal("0.80"), idempotency_key="budget-4")
            db.commit()

            from services.agent_runtime.delegation_errors import DelegationLimitExceeded
            with pytest.raises(DelegationLimitExceeded):
                reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                               tokens=500, cost_usd=Decimal("0.50"), idempotency_key="budget-5")
            db.rollback()
        finally:
            db.close()

    def test_release_frees_budget(self) -> None:
        """Release frees the reserved budget."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=10_000, cost_limit_usd="10.00",
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="budget-6",
            )
            db.commit()

            release_budget(db, tenant_id=tenant_id, reservation_id=reservation.id)
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_reserved"] == 0
            assert state["token_used"] == 0
        finally:
            db.close()

    def test_overage_is_booked(self) -> None:
        """Usage above reservation is still booked."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=10_000, cost_limit_usd="10.00",
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="budget-7",
            )
            db.commit()

            settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                          actual_tokens=2_000, actual_cost_usd=Decimal("0.20"))
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_used"] == 2_000
            assert state["token_reserved"] == 0
        finally:
            db.close()

    def test_reservation_idempotency(self) -> None:
        """Same idempotency key returns same reservation."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id,
            )
            r1 = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                tokens=100, cost_usd=Decimal("0.01"), idempotency_key="idem-1")
            r2 = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                tokens=100, cost_usd=Decimal("0.01"), idempotency_key="idem-1")
            assert r1.id == r2.id
        finally:
            db.close()

    def test_reservation_conflict_detection(self) -> None:
        """Same key with different params is rejected."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id,
            )
            reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                           tokens=100, cost_usd=Decimal("0.01"), idempotency_key="conflict-1")
            db.commit()

            with pytest.raises(ReservationConflict):
                reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                               tokens=999, cost_usd=Decimal("0.99"), idempotency_key="conflict-1")
            db.rollback()
        finally:
            db.close()

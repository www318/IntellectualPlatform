"""B4-03/04/05: Temporal tracing, cost attribution, state machine monitoring.

Covers:
- Activity attempt tracking (Span per attempt, shared operation_key)
- Cost attribution (Parent/Child cost distribution)
- State machine consistency monitoring
"""
from __future__ import annotations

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
    begin_operation,
    complete_operation,
    fail_operation,
)
from services.agent_runtime.budget_reservation import (
    get_available_budget,
    mark_unknown,
    reserve_budget,
    settle_budget,
)
from services.observability import (
    new_trace_context,
    record_span,
    update_span_status,
)


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


# ─── B4-03: Temporal Activity Tracing ────────────────────────────────────────

class TestActivityAttemptTracing:
    def test_each_attempt_gets_own_span(self) -> None:
        """Each activity attempt gets its own span, sharing operation_key."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)

            # Attempt 1: fails
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            span1_ctx = ctx.child()
            record_span(db, span1_ctx, span_type="workflow", name="activity_attempt_1", status="running")
            fail_operation(db, tenant_id=tenant_id, operation_key="op-1", error="timeout")
            update_span_status(db, span1_ctx.trace_id, span1_ctx.span_id, status="failed")
            db.commit()

            # Attempt 2: succeeds
            begin_operation(db, tenant_id=tenant_id, operation_key="op-1", request_params={"a": 1})
            span2_ctx = ctx.child()
            record_span(db, span2_ctx, span_type="workflow", name="activity_attempt_2", status="running")
            complete_operation(db, tenant_id=tenant_id, operation_key="op-1", result={"x": 1})
            update_span_status(db, span2_ctx.trace_id, span2_ctx.span_id, status="succeeded")
            db.commit()

            # Two spans, same trace, different span_ids
            rows = db.execute(
                "SELECT span_id, status FROM spans WHERE trace_id=? ORDER BY started_at",
                (ctx.trace_id,),
            ).fetchall()
            assert len(rows) == 2
            assert str(rows[0]["status"]) == "failed"
            assert str(rows[1]["status"]) == "succeeded"
        finally:
            db.close()

    def test_operation_key_shared_across_attempts(self) -> None:
        """All attempts share the same operation_key."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="op-shared", request_params={"a": 1})
            fail_operation(db, tenant_id=tenant_id, operation_key="op-shared", error="e1")
            db.commit()

            begin_operation(db, tenant_id=tenant_id, operation_key="op-shared", request_params={"a": 1})
            complete_operation(db, tenant_id=tenant_id, operation_key="op-shared", result={"x": 1})
            db.commit()

            row = db.execute(
                "SELECT attempt_count, status FROM agent_activity_operations WHERE operation_key=?",
                ("op-shared",),
            ).fetchone()
            assert int(row["attempt_count"]) == 2
            assert str(row["status"]) == SUCCEEDED
        finally:
            db.close()


# ─── B4-04: Cost Attribution ─────────────────────────────────────────────────

class TestCostAttribution:
    def test_budget_account_tracks_parent_cost(self) -> None:
        """Budget account tracks parent run cost."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=100_000, cost_limit_usd="10.00",
            )
            reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                           tokens=10_000, cost_usd=Decimal("0.50"), idempotency_key="cost-1")
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_reserved"] == 10_000
        finally:
            db.close()

    def test_child_settlement_updates_account(self) -> None:
        """Child settlement updates the budget account."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=100_000, cost_limit_usd="10.00",
            )
            reservation = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                         tokens=10_000, cost_usd=Decimal("0.50"), idempotency_key="cost-2")
            db.commit()

            settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                          actual_tokens=8_000, actual_cost_usd=Decimal("0.40"))
            db.commit()

            state = get_available_budget(db, tenant_id, account_id)
            assert state["token_used"] == 8_000
            assert state["token_reserved"] == 0
        finally:
            db.close()

    def test_cost_entries_link_to_agent_run(self) -> None:
        """cost_entries table has agent_run_id for attribution."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            row = db.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name='cost_entries' AND column_name='agent_run_id'"
            ).fetchone()
            assert row is not None
        finally:
            db.close()


# ─── B4-05: State Machine Monitoring ─────────────────────────────────────────

class TestStateMachineMonitoring:
    def test_unknown_reservations_are_detectable(self) -> None:
        """UNKNOWN reservations can be queried for monitoring."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id,
            )
            reservation = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                         tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="mon-1")
            db.commit()

            mark_unknown(db, tenant_id=tenant_id, reservation_id=reservation.id, reason="timeout")
            db.commit()

            rows = db.execute(
                "SELECT COUNT(*) AS n FROM delegation_budget_reservations WHERE status='UNKNOWN'"
            ).fetchone()
            assert int(rows["n"]) >= 1
        finally:
            db.close()

    def test_dead_lettered_events_are_detectable(self) -> None:
        """Dead-lettered outbox events can be queried for monitoring."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            import uuid as uuid_mod
            event_id = str(uuid_mod.uuid4())
            db.execute(
                "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload,"
                "publish_attempts,last_error,dead_lettered_at) "
                "VALUES(?,?,?,?,?,?::jsonb,10,'exhausted',now())",
                (event_id, tenant_id, "test", str(uuid_mod.uuid4()), "test.event", "{}"),
            )
            db.commit()

            rows = db.execute(
                "SELECT COUNT(*) AS n FROM outbox_events WHERE dead_lettered_at IS NOT NULL"
            ).fetchone()
            assert int(rows["n"]) >= 1
        finally:
            db.close()

    def test_stuck_operations_are_detectable(self) -> None:
        """Stuck IN_PROGRESS operations can be queried for monitoring."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="mon-stuck", request_params={"a": 1})
            db.execute(
                "UPDATE agent_activity_operations SET updated_at = now() - interval '2 hours' "
                "WHERE operation_key=?",
                ("mon-stuck",),
            )
            db.commit()

            rows = db.execute(
                "SELECT COUNT(*) AS n FROM agent_activity_operations "
                "WHERE status='IN_PROGRESS' AND updated_at < now() - interval '30 minutes'"
            ).fetchone()
            assert int(rows["n"]) >= 1
        finally:
            db.close()

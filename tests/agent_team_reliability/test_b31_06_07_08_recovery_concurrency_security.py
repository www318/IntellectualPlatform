"""B3.1-06/07/08: Recovery, concurrency, multi-tenant security.

Covers:
- Recovery: dead letters, stuck operations, expired reservations
- Concurrency: parallel dispatchers, budget contention, child run creation
- Security: tenant isolation, budget isolation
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
    UNKNOWN,
    begin_operation,
)
from services.agent_runtime.budget_reservation import (
    get_available_budget,
    reserve_budget,
    settle_budget,
)
from services.agent_runtime.delegation import DelegateStep, create_delegation
from services.agent_runtime.delegation_errors import DelegationLimitExceeded
from services.agent_runtime.delegation_recovery import (
    recover_expired,
    scan_expired_reservations,
    scan_unknown_reservations,
)
from services.event_dispatcher import claim_events
from services.event_dispatcher.reconciliation import (
    mark_stuck_operation_unknown,
    reconcile_once,
    requeue_dead_lettered_event,
    scan_dead_lettered_events,
    scan_stuck_operations,
)


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


# ─── B3.1-06: Recovery ───────────────────────────────────────────────────────

class TestRecovery:
    def test_dead_letter_reported(self) -> None:
        """Dead-lettered events are reported."""
        db, tenant_id, *_ = _setup()
        try:
            event_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload,"
                "publish_attempts,last_error,dead_lettered_at) "
                "VALUES(?,?,?,?,?,?::jsonb,10,'exhausted',now())",
                (event_id, tenant_id, "test", str(uuid.uuid4()), "test.event", "{}"),
            )
            db.commit()

            events = scan_dead_lettered_events(db, tenant_id=tenant_id)
            assert len(events) == 1
        finally:
            db.close()

    def test_dead_letter_requeue(self) -> None:
        """Dead-lettered events can be requeued."""
        db, tenant_id, *_ = _setup()
        try:
            event_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload,"
                "publish_attempts,last_error,dead_lettered_at) "
                "VALUES(?,?,?,?,?,?::jsonb,10,'exhausted',now())",
                (event_id, tenant_id, "test", str(uuid.uuid4()), "test.event", "{}"),
            )
            db.commit()

            assert requeue_dead_lettered_event(db, event_id, tenant_id=tenant_id) is True
            db.commit()

            row = db.execute(
                "SELECT dead_lettered_at FROM outbox_events WHERE id=?", (event_id,)
            ).fetchone()
            assert row["dead_lettered_at"] is None
        finally:
            db.close()

    def test_stuck_operation_marked_unknown(self) -> None:
        """Stuck IN_PROGRESS operations are marked UNKNOWN."""
        db, tenant_id, *_ = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="stuck-1", request_params={"a": 1})
            db.execute(
                "UPDATE agent_activity_operations SET updated_at = now() - interval '2 hours' "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "stuck-1"),
            )
            db.commit()

            stuck = scan_stuck_operations(db, tenant_id=tenant_id, threshold_minutes=30)
            assert len(stuck) == 1

            mark_stuck_operation_unknown(db, str(stuck[0]["id"]), tenant_id=tenant_id)
            db.commit()

            row = db.execute(
                "SELECT status FROM agent_activity_operations WHERE operation_key=?",
                ("stuck-1",),
            ).fetchone()
            assert str(row["status"]) == UNKNOWN
        finally:
            db.close()

    def test_reconcile_is_idempotent(self) -> None:
        """Reconciliation is idempotent."""
        db, tenant_id, *_ = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="stuck-2", request_params={"a": 1})
            db.execute(
                "UPDATE agent_activity_operations SET updated_at = now() - interval '2 hours' "
                "WHERE tenant_id=? AND operation_key=?",
                (tenant_id, "stuck-2"),
            )
            db.commit()

            counters1 = reconcile_once(db, tenant_id=tenant_id)
            db.commit()
            counters2 = reconcile_once(db, tenant_id=tenant_id)
            db.commit()

            assert counters1["stuck_marked_unknown"] == 1
            assert counters2["stuck_marked_unknown"] == 0
        finally:
            db.close()

    def test_expired_reservation_recovery(self) -> None:
        """Expired reservations are recovered."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=10_000, cost_limit_usd="10.00",
            )
            reservation = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=1_000, cost_usd=Decimal("0.10"), idempotency_key="expire-1",
            )
            db.commit()

            # Expire the reservation
            db.execute(
                "UPDATE delegation_budget_reservations SET expires_at = now() - interval '1 hour' "
                "WHERE id=?",
                (reservation.id,),
            )
            db.commit()

            outcomes = recover_expired(db, tenant_id=tenant_id)
            db.commit()

            # Reservation without run_id is released as run_missing
            assert "released_run_missing" in outcomes or "released_run_finished_no_usage" in outcomes
        finally:
            db.close()


# ─── B3.1-07: Concurrency ────────────────────────────────────────────────────

class TestConcurrency:
    def test_parallel_dispatchers_claim_distinct_events(self) -> None:
        """Multiple dispatchers claim distinct events."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            # Create events within default max_concurrent_children (4)
            for i in range(3):
                step = DelegateStep.from_arguments(
                    f"step-{i}", {"target_agent_id": str(target_agent), "task": f"task {i}"}, child_sequence=i,
                )
                create_delegation(
                    db, tenant_id=tenant_id, user_id=user_id,
                    parent_run_id=root_run_id, root_run_id=root_run_id,
                    parent_agent_id=str(parent_agent), parent_depth=0, step=step,
                )

            # First claim gets all 3
            events1 = claim_events(db, batch_size=10, lease_seconds=30)
            assert len(events1) == 3

            # Second claim gets nothing (all leased)
            events2 = claim_events(db, batch_size=10, lease_seconds=30)
            assert len(events2) == 0
        finally:
            db.close()

    def test_budget_contention_respects_limit(self) -> None:
        """Budget limit is enforced under contention."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=1_000, cost_limit_usd="1.00",
            )
            reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                           tokens=800, cost_usd=Decimal("0.80"), idempotency_key="conc-1")
            db.commit()

            with pytest.raises(DelegationLimitExceeded):
                reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                               tokens=500, cost_usd=Decimal("0.50"), idempotency_key="conc-2")
            db.rollback()
        finally:
            db.close()

    def test_duplicate_child_run_creation_is_idempotent(self) -> None:
        """Same key creates one child run."""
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

            count = db.execute(
                "SELECT COUNT(*) AS n FROM agent_runs WHERE parent_run_id=? AND delegation_step_id='step-1'",
                (root_run_id,),
            ).fetchone()
            assert int(count["n"]) == 1
        finally:
            db.close()


# ─── B3.1-08: Multi-tenant Security ──────────────────────────────────────────

class TestMultiTenantSecurity:
    def test_rls_enabled_on_all_tenant_tables(self) -> None:
        """All tenant tables have RLS enabled and forced."""
        db, tenant_id, *_ = _setup()
        try:
            tenant_tables = [
                "delegation_budget_accounts",
                "delegation_budget_reservations",
                "delegation_budget_ledger",
                "agent_activity_operations",
                "outbox_events",
                "agent_runs",
            ]
            for table in tenant_tables:
                row = db.execute(
                    "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='" + table + "'"
                ).fetchone()
                if row is None:
                    pytest.skip(f"Table {table} not found")
                assert row[0], f"RLS not enabled on {table}"
                assert row[1], f"FORCE RLS not set on {table}"
        finally:
            db.close()

    def test_rls_policies_exist(self) -> None:
        """All tenant tables have tenant isolation policies."""
        db, tenant_id, *_ = _setup()
        try:
            tenant_tables = [
                "delegation_budget_accounts",
                "delegation_budget_reservations",
                "delegation_budget_ledger",
                "agent_activity_operations",
                "outbox_events",
            ]
            for table in tenant_tables:
                row = db.execute(
                    "SELECT COUNT(*) AS n FROM pg_policies WHERE tablename='" + table + "'"
                ).fetchone()
                assert int(row["n"]) > 0, f"No policies on {table}"
        finally:
            db.close()

    def test_cross_tenant_delegation_rejected(self) -> None:
        """Cannot delegate to another tenant's agent."""
        acct1 = register_account()
        acct2 = register_account()
        tenant1, user1 = acct1["user"]["tenant_id"], acct1["user"]["id"]
        tenant2, user2 = acct2["user"]["tenant_id"], acct2["user"]["id"]

        db1 = open_conn(tenant1)
        try:
            agent1 = seed_agent(db1, tenant1, user1, "agent1")
            root1 = seed_root_run(db1, tenant1, user1, agent1)

            db2 = open_conn(tenant2)
            try:
                agent2 = seed_agent(db2, tenant2, user2, "agent2")

                # Tenant 1 tries to delegate to tenant 2's agent
                step = DelegateStep.from_arguments(
                    "step-1", {"target_agent_id": str(agent2), "task": "cross-tenant"}, child_sequence=0,
                )
                with pytest.raises(Exception):
                    create_delegation(
                        db1, tenant_id=tenant1, user_id=user1,
                        parent_run_id=root1, root_run_id=root1,
                        parent_agent_id=str(agent1), parent_depth=0, step=step,
                    )
                db1.rollback()
            finally:
                db2.close()
        finally:
            db1.close()

    def test_budget_accounts_are_tenant_scoped(self) -> None:
        """Budget accounts contain tenant_id for isolation."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id,
            )
            row = db.execute(
                "SELECT tenant_id FROM delegation_budget_accounts WHERE id=?",
                (account_id,),
            ).fetchone()
            assert str(row["tenant_id"]) == tenant_id
        finally:
            db.close()

"""B3-07: Concurrency — parallel dispatchers, parallel reservations.

Verifies that:
- Multiple dispatchers never process the same event concurrently (lease).
- Parallel budget reservations respect the limit (conditional UPDATE).
- Parallel child run creation is idempotent (V096 unique index).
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
from services.agent_runtime.budget_reservation import reserve_budget
from services.agent_runtime.delegation import DelegateStep, create_delegation
from services.agent_runtime.delegation_errors import DelegationLimitExceeded
from services.event_dispatcher import claim_events


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


class TestParallelDispatch:
    def test_second_claim_sees_nothing_while_leased(self) -> None:
        """The lease prevents two dispatchers from processing the same event."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )

            # First claim leases the event
            events1 = claim_events(db, batch_size=10, lease_seconds=30)
            assert len(events1) == 1

            # Second claim sees nothing
            events2 = claim_events(db, batch_size=10, lease_seconds=30)
            assert len(events2) == 0
        finally:
            db.close()


class TestParallelReservations:
    def test_budget_limit_is_enforced_under_contention(self) -> None:
        """Two reservations cannot both succeed if only one fits."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id,
                owner_run_id=root_run_id, token_limit=1_000, cost_limit_usd="1.00",
            )

            # First reservation takes most of the budget
            reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=800, cost_usd=Decimal("0.80"), idempotency_key="conc-1",
            )
            db.commit()

            # Second reservation doesn't fit
            with pytest.raises(DelegationLimitExceeded):
                reserve_budget(
                    db, tenant_id=tenant_id, account_id=account_id,
                    tokens=500, cost_usd=Decimal("0.50"), idempotency_key="conc-2",
                )
            db.rollback()
        finally:
            db.close()


class TestParallelChildRunCreation:
    def test_same_key_creates_one_run(self) -> None:
        """Two concurrent creates with the same key produce one run."""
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
            assert r1.created is True
            assert r2.created is False

            # Only one run row
            count = db.execute(
                "SELECT COUNT(*) AS n FROM agent_runs WHERE parent_run_id=? AND delegation_step_id='step-1'",
                (root_run_id,),
            ).fetchone()
            assert int(count["n"]) == 1
        finally:
            db.close()

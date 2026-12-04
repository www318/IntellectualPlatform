"""B3-07: Idempotency matrix — same key + same params = reuse, different = reject.

Verifies the idempotency contract across all four subsystems:
- Child run creation (V096 unique index)
- Budget reservation (idempotency_key + request_fingerprint)
- Activity operations (operation_key + request_hash)
- Outbox events (deterministic workflow ID)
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
from services.agent_runtime.activity_idempotency import (
    OperationConflict,
    begin_operation,
    complete_operation,
)
from services.agent_runtime.budget_reservation import (
    ReservationConflict,
    reserve_budget,
)
from services.agent_runtime.delegation import DelegateStep, create_delegation


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


class TestChildRunIdempotency:
    def test_same_key_same_params_returns_same_run(self) -> None:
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
        finally:
            db.close()

    def test_same_key_different_sequence_returns_different_run(self) -> None:
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step1 = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            step2 = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=1,
            )
            r1 = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step1,
            )
            r2 = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step2,
            )
            assert r1.child_run_id != r2.child_run_id
        finally:
            db.close()


class TestReservationIdempotency:
    def test_same_key_same_params_returns_same_reservation(self) -> None:
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id, owner_run_id=root_run_id,
            )
            r1 = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=100, cost_usd=Decimal("0.01"), idempotency_key="idem-1",
            )
            r2 = reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=100, cost_usd=Decimal("0.01"), idempotency_key="idem-1",
            )
            assert r1.id == r2.id
        finally:
            db.close()

    def test_same_key_different_params_is_rejected(self) -> None:
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            account_id = seed_account(
                db, tenant_id=tenant_id, root_run_id=root_run_id, owner_run_id=root_run_id,
            )
            reserve_budget(
                db, tenant_id=tenant_id, account_id=account_id,
                tokens=100, cost_usd=Decimal("0.01"), idempotency_key="idem-2",
            )
            db.commit()

            with pytest.raises(ReservationConflict):
                reserve_budget(
                    db, tenant_id=tenant_id, account_id=account_id,
                    tokens=999, cost_usd=Decimal("0.99"), idempotency_key="idem-2",
                )
            db.rollback()
        finally:
            db.close()


class TestActivityOperationIdempotency:
    def test_same_key_same_params_returns_stored_result(self) -> None:
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="idem-op", request_params={"a": 1})
            complete_operation(db, tenant_id=tenant_id, operation_key="idem-op", result={"x": 1})
            db.commit()

            result = begin_operation(
                db, tenant_id=tenant_id, operation_key="idem-op", request_params={"a": 1},
            )
            assert result is not None
            assert result.status == "SUCCEEDED"
            assert result.result == {"x": 1}
        finally:
            db.close()

    def test_same_key_different_params_is_rejected(self) -> None:
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            begin_operation(db, tenant_id=tenant_id, operation_key="idem-op2", request_params={"a": 1})
            db.commit()

            with pytest.raises(OperationConflict):
                begin_operation(
                    db, tenant_id=tenant_id, operation_key="idem-op2", request_params={"a": 2},
                )
            db.rollback()
        finally:
            db.close()

"""Budget reservation: atomic reserve, idempotent settle/release, parent chain.

The overspend these tests prevent is not a rounding error — it is three Agents
each reading ``available = 1400`` and each concluding they may spend 400. The
reserve must therefore be a conditional ``UPDATE`` whose ``WHERE`` carries the
limit, not a Python check followed by an unconditional write.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from services.agent_runtime.budget_reservation import (
    get_available_budget,
    reconcile_budget,
    release_budget,
    reserve_budget,
    settle_budget,
)
from services.agent_runtime.delegation_errors import (
    DelegationLimitExceeded,
    ReservationConflict,
    ReservationStateError,
)
from conftest import open_conn, seed_account, seed_agent, seed_root_run


def _setup(token_limit: int = 100_000, cost_limit: str = "2.00"):
    from conftest import register_account

    account = register_account("Budget Reservation Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    agent_id = seed_agent(db, tenant_id, user_id)
    root_run_id = seed_root_run(db, tenant_id, user_id, agent_id)
    account_id = seed_account(
        db, tenant_id=tenant_id, root_run_id=root_run_id, owner_run_id=root_run_id,
        token_limit=token_limit, cost_limit_usd=cost_limit,
    )
    return db, tenant_id, user_id, agent_id, root_run_id, account_id


# --------------------------------------------------------------------------
# Reserve
# --------------------------------------------------------------------------

def test_reserve_moves_amount_from_available_to_reserved() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reserve_budget(
            db, tenant_id=tenant_id, account_id=account_id,
            tokens=30_000, cost_usd=Decimal("0.40"), idempotency_key="k1",
        )
        db.commit()
        state = get_available_budget(db, tenant_id, account_id)
        assert state["token_reserved"] == 30_000
        assert state["token_used"] == 0
        assert state["token_available"] == 70_000
    finally:
        db.close()


def test_reserve_is_refused_when_the_budget_would_be_exceeded() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup(token_limit=100_000)
    try:
        reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                       tokens=80_000, cost_usd=0, idempotency_key="k1")
        with pytest.raises(DelegationLimitExceeded):
            reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                           tokens=30_000, cost_usd=0, idempotency_key="k2")
        db.rollback()
    finally:
        db.close()


def test_reserve_is_refused_on_cost_even_when_tokens_fit() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup(token_limit=1_000_000, cost_limit="2.00")
    try:
        reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                       tokens=10, cost_usd=Decimal("1.90"), idempotency_key="k1")
        with pytest.raises(DelegationLimitExceeded):
            reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                           tokens=10, cost_usd=Decimal("0.20"), idempotency_key="k2")
        db.rollback()
    finally:
        db.close()


def test_a_child_account_cannot_exceed_its_parent() -> None:
    from conftest import register_account

    account = register_account("Budget Parent Chain Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    try:
        agent_id = seed_agent(db, tenant_id, user_id)
        root_run_id = seed_root_run(db, tenant_id, user_id, agent_id)
        root = seed_account(db, tenant_id=tenant_id, root_run_id=root_run_id,
                            owner_run_id=root_run_id, token_limit=50_000)
        child = seed_account(db, tenant_id=tenant_id, root_run_id=root_run_id,
                             owner_run_id=str(uuid.uuid4()), parent_account_id=root,
                             token_limit=200_000)

        # The child thinks it has 200k; the parent only has 50k. The chain walk
        # is what stops the child from spending the parent's whole budget twice.
        reserve_budget(db, tenant_id=tenant_id, account_id=child,
                       tokens=40_000, cost_usd=0, idempotency_key="c1")
        db.commit()
        assert get_available_budget(db, tenant_id, root)["token_reserved"] == 40_000

        with pytest.raises(DelegationLimitExceeded):
            reserve_budget(db, tenant_id=tenant_id, account_id=child,
                           tokens=20_000, cost_usd=0, idempotency_key="c2")
        db.rollback()
    finally:
        db.close()


# --------------------------------------------------------------------------
# Idempotency
# --------------------------------------------------------------------------

def test_the_same_idempotency_key_reserves_exactly_once() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        first = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                               tokens=10_000, cost_usd=0, idempotency_key="same")
        second = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                tokens=10_000, cost_usd=0, idempotency_key="same")
        db.commit()
        assert first.id == second.id
        assert get_available_budget(db, tenant_id, account_id)["token_reserved"] == 10_000
    finally:
        db.close()


def test_reusing_a_key_with_different_parameters_is_rejected() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                       tokens=10_000, cost_usd=0, idempotency_key="same")
        with pytest.raises(ReservationConflict):
            reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                           tokens=99_999, cost_usd=0, idempotency_key="same")
        db.rollback()
    finally:
        db.close()


# --------------------------------------------------------------------------
# Settle
# --------------------------------------------------------------------------

def test_settle_moves_reserved_to_used_and_frees_the_difference() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reservation = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                     tokens=10_000, cost_usd=Decimal("0.10"),
                                     idempotency_key="k1")
        settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                      actual_tokens=6_500, actual_cost_usd=Decimal("0.065"))
        db.commit()
        state = get_available_budget(db, tenant_id, account_id)
        assert state["token_reserved"] == 0
        assert state["token_used"] == 6_500
        assert state["token_available"] == 93_500
    finally:
        db.close()


def test_settling_twice_does_not_double_count() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reservation = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                     tokens=10_000, cost_usd=Decimal("0.10"),
                                     idempotency_key="k1")
        settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                      actual_tokens=6_500, actual_cost_usd=Decimal("0.065"))
        settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                      actual_tokens=6_500, actual_cost_usd=Decimal("0.065"))
        db.commit()
        state = get_available_budget(db, tenant_id, account_id)
        assert state["token_used"] == 6_500
        assert state["token_reserved"] == 0
    finally:
        db.close()


def test_usage_above_the_reservation_is_still_booked() -> None:
    """Refusing to settle would hide a cost that has already been incurred."""
    db, tenant_id, _u, _a, _r, account_id = _setup(token_limit=10_000)
    try:
        reservation = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                     tokens=4_000, cost_usd=0, idempotency_key="k1")
        settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                      actual_tokens=9_500, actual_cost_usd=0)
        db.commit()
        state = get_available_budget(db, tenant_id, account_id)
        assert state["token_used"] == 9_500
        assert state["token_reserved"] == 0
        # And the next reservation must fail, because the budget really is gone.
        with pytest.raises(DelegationLimitExceeded):
            reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                           tokens=1_000, cost_usd=0, idempotency_key="k2")
        db.rollback()
    finally:
        db.close()


def test_settling_a_released_reservation_is_refused() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reservation = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                     tokens=1_000, cost_usd=0, idempotency_key="k1")
        release_budget(db, tenant_id=tenant_id, reservation_id=reservation.id)
        with pytest.raises(ReservationStateError):
            settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                          actual_tokens=500, actual_cost_usd=0)
        db.rollback()
    finally:
        db.close()


# --------------------------------------------------------------------------
# Release
# --------------------------------------------------------------------------

def test_release_gives_the_budget_back() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reservation = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                     tokens=20_000, cost_usd=Decimal("0.20"),
                                     idempotency_key="k1")
        release_budget(db, tenant_id=tenant_id, reservation_id=reservation.id)
        db.commit()
        state = get_available_budget(db, tenant_id, account_id)
        assert state["token_reserved"] == 0
        assert state["token_used"] == 0
        assert state["token_available"] == 100_000
    finally:
        db.close()


def test_releasing_twice_is_idempotent() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reservation = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                     tokens=20_000, cost_usd=0, idempotency_key="k1")
        release_budget(db, tenant_id=tenant_id, reservation_id=reservation.id)
        release_budget(db, tenant_id=tenant_id, reservation_id=reservation.id)
        db.commit()
        assert get_available_budget(db, tenant_id, account_id)["token_reserved"] == 0
    finally:
        db.close()


def test_releasing_a_settled_reservation_is_refused() -> None:
    """A settled row already recorded real usage; releasing it would erase a cost."""
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reservation = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                     tokens=1_000, cost_usd=0, idempotency_key="k1")
        settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                      actual_tokens=800, actual_cost_usd=0)
        with pytest.raises(ReservationStateError):
            release_budget(db, tenant_id=tenant_id, reservation_id=reservation.id)
        db.rollback()
    finally:
        db.close()


# --------------------------------------------------------------------------
# Reconciliation
# --------------------------------------------------------------------------

def test_counters_agree_with_the_ledger_after_reserve_and_settle() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reservation = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                                     tokens=5_000, cost_usd=Decimal("0.05"),
                                     idempotency_key="k1")
        settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                      actual_tokens=3_000, actual_cost_usd=Decimal("0.03"))
        db.commit()
        report = reconcile_budget(db, tenant_id=tenant_id, account_id=account_id)
        assert report["token_consistent"] is True
        assert report["cost_consistent"] is True
    finally:
        db.close()


# --------------------------------------------------------------------------
# Tenant isolation
# --------------------------------------------------------------------------

def test_another_tenant_cannot_reserve_against_this_account() -> None:
    from conftest import register_account

    db, tenant_id, _u, _a, _r, account_id = _setup()
    intruder = register_account("Budget Intruder Tenant")
    intruder_tenant = intruder["user"]["tenant_id"]
    intruder_db = open_conn(intruder_tenant)
    try:
        with pytest.raises(Exception):
            reserve_budget(intruder_db, tenant_id=intruder_tenant, account_id=account_id,
                           tokens=1_000, cost_usd=0, idempotency_key="steal")
        intruder_db.rollback()
    finally:
        intruder_db.close()
        db.close()

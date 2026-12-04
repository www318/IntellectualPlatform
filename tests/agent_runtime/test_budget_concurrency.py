"""Budget under real concurrency, against real PostgreSQL.

Every contender here runs on its own connection in its own transaction. A
shared connection would serialise them and the test would pass even if the
reserve were a plain read-then-write — which is exactly the bug these tests
exist to prevent.

The reference case: a 100000-token budget and 20 callers asking for 10000 each.
Ten must win, ten must be refused, and the total reserved must be exactly
100000 — never 110000, never 105000.
"""

from __future__ import annotations

import concurrent.futures
from decimal import Decimal

import pytest

from services.agent_runtime.budget_reservation import (
    get_available_budget,
    reconcile_budget,
    reserve_budget,
    settle_budget,
)
from services.agent_runtime.delegation_errors import DelegationLimitExceeded
from conftest import open_conn, seed_account, seed_agent, seed_root_run

CONTENDERS = 20
PER_REQUEST = 10_000


def _setup(token_limit: int):
    from conftest import register_account

    account = register_account("Budget Concurrency Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    try:
        agent_id = seed_agent(db, tenant_id, user_id)
        root_run_id = seed_root_run(db, tenant_id, user_id, agent_id)
        account_id = seed_account(
            db, tenant_id=tenant_id, root_run_id=root_run_id, owner_run_id=root_run_id,
            token_limit=token_limit, cost_limit_usd="10.00",
        )
    finally:
        db.close()
    return tenant_id, user_id, root_run_id, account_id


def _try_reserve(tenant_id: str, account_id: str, key: str, tokens: int) -> str:
    """One independent connection and transaction per contender."""
    db = open_conn(tenant_id)
    try:
        reservation = reserve_budget(
            db,
            tenant_id=tenant_id,
            account_id=account_id,
            tokens=tokens,
            cost_usd=Decimal("0"),
            idempotency_key=key,
        )
        db.commit()
        return "reserved"
    except DelegationLimitExceeded:
        db.rollback()
        return "rejected"
    finally:
        db.close()


def test_twenty_contenders_cannot_oversubscribe_a_budget() -> None:
    tenant_id, _u, _r, account_id = _setup(100_000)

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONTENDERS) as pool:
        outcomes = list(pool.map(
            lambda index: _try_reserve(tenant_id, account_id, f"key-{index}", PER_REQUEST),
            range(CONTENDERS),
        ))

    reserved = outcomes.count("reserved")
    rejected = outcomes.count("rejected")
    assert reserved == 10, f"expected 10 winners, got {reserved} ({outcomes})"
    assert rejected == 10

    db = open_conn(tenant_id)
    try:
        state = get_available_budget(db, tenant_id, account_id)
        assert state["token_reserved"] == 100_000, "reserved must equal the limit exactly"
        assert state["token_available"] == 0
        assert state["token_used"] == 0
    finally:
        db.close()


def test_reserved_never_exceeds_the_limit_at_any_point() -> None:
    tenant_id, _u, _r, account_id = _setup(50_000)

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONTENDERS) as pool:
        list(pool.map(
            lambda index: _try_reserve(tenant_id, account_id, f"key-{index}", 5_000),
            range(CONTENDERS),
        ))

    db = open_conn(tenant_id)
    try:
        state = get_available_budget(db, tenant_id, account_id)
        assert state["token_reserved"] <= 50_000
        assert state["token_reserved"] % 5_000 == 0
        report = reconcile_budget(db, tenant_id=tenant_id, account_id=account_id)
        assert report["token_consistent"] is True
    finally:
        db.close()


def test_a_child_cannot_outbid_its_parent_under_concurrency() -> None:
    from conftest import register_account
    import uuid

    account = register_account("Budget Chain Concurrency Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    try:
        agent_id = seed_agent(db, tenant_id, user_id)
        root_run_id = seed_root_run(db, tenant_id, user_id, agent_id)
        root = seed_account(db, tenant_id=tenant_id, root_run_id=root_run_id,
                            owner_run_id=root_run_id, token_limit=40_000)
        child_a = seed_account(db, tenant_id=tenant_id, root_run_id=root_run_id,
                               owner_run_id=str(uuid.uuid4()), parent_account_id=root,
                               token_limit=40_000)
        child_b = seed_account(db, tenant_id=tenant_id, root_run_id=root_run_id,
                               owner_run_id=str(uuid.uuid4()), parent_account_id=root,
                               token_limit=40_000)
    finally:
        db.close()

    # Both children think they have 40k; together they only have 40k.
    def contend(index: int) -> str:
        target = child_a if index % 2 == 0 else child_b
        return _try_reserve(tenant_id, target, f"chain-{index}", 15_000)

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONTENDERS) as pool:
        outcomes = list(pool.map(contend, range(CONTENDERS)))

    db = open_conn(tenant_id)
    try:
        root_state = get_available_budget(db, tenant_id, root)
        assert root_state["token_reserved"] <= 40_000, (
            f"parent oversubscribed: {root_state['token_reserved']}"
        )
        assert outcomes.count("reserved") <= 3
    finally:
        db.close()


def test_concurrent_settle_and_release_do_not_corrupt_counters() -> None:
    tenant_id, _u, _r, account_id = _setup(100_000)

    keys = [f"mix-{index}" for index in range(10)]
    for key in keys:
        _try_reserve(tenant_id, account_id, key, 5_000)

    def settle(index: int) -> str:
        db = open_conn(tenant_id)
        try:
            row = db.execute(
                "SELECT id FROM delegation_budget_reservations "
                "WHERE tenant_id=? AND account_id=? AND idempotency_key=?",
                (tenant_id, account_id, f"mix-{index}"),
            ).fetchone()
            if row is None:
                return "missing"
            if index % 2 == 0:
                settle_budget(db, tenant_id=tenant_id, reservation_id=str(row["id"]),
                              actual_tokens=4_000, actual_cost_usd=0)
            else:
                from services.agent_runtime.budget_reservation import release_budget

                release_budget(db, tenant_id=tenant_id, reservation_id=str(row["id"]))
            db.commit()
            return "ok"
        finally:
            db.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(settle, range(10)))

    db = open_conn(tenant_id)
    try:
        state = get_available_budget(db, tenant_id, account_id)
        assert state["token_reserved"] == 0
        assert state["token_used"] == 5 * 4_000
        assert state["token_available"] == 100_000 - 20_000
        report = reconcile_budget(db, tenant_id=tenant_id, account_id=account_id)
        assert report["token_consistent"] is True, report
        assert report["counter_token_used"] >= 0
        assert report["counter_token_reserved"] >= 0
    finally:
        db.close()

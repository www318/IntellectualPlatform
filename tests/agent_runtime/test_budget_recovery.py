"""Recovery: reclaiming budget a crashed process left promised.

A reservation is a promise. When the process that made it dies, the promise
still stands and the budget stays locked unless something reclaims it — and the
reclaim has to distinguish "nothing was spent" from "something was spent and we
never saw the receipt", because treating the second as the first is how real
spend goes missing.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from services.agent_runtime.budget_reservation import (
    get_available_budget,
    mark_unknown,
    reserve_budget,
)
from services.agent_runtime.delegation_recovery import (
    recover_expired,
    recover_reservation,
    repair_missing_agent_versions,
    scan_expired_reservations,
)
from conftest import open_conn, seed_account, seed_agent, seed_root_run


def _setup():
    from conftest import register_account

    account = register_account("Budget Recovery Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    agent_id = seed_agent(db, tenant_id, user_id)
    root_run_id = seed_root_run(db, tenant_id, user_id, agent_id)
    account_id = seed_account(
        db, tenant_id=tenant_id, root_run_id=root_run_id, owner_run_id=root_run_id,
        token_limit=100_000, cost_limit_usd="5.00",
    )
    return db, tenant_id, user_id, agent_id, root_run_id, account_id


def _expire(db, reservation_id: str) -> None:
    db.execute(
        "UPDATE delegation_budget_reservations SET expires_at = now() - interval '1 hour' "
        "WHERE id=?",
        (reservation_id,),
    )
    db.commit()


# --------------------------------------------------------------------------
# Expired reservation with no run
# --------------------------------------------------------------------------

def test_an_expired_reservation_for_a_missing_run_is_released() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reservation = reserve_budget(
            db, tenant_id=tenant_id, account_id=account_id,
            tokens=10_000, cost_usd=Decimal("0.10"), idempotency_key="k1",
        )
        db.commit()
        _expire(db, reservation.id)

        outcomes = recover_expired(db, tenant_id=tenant_id)
        db.commit()
        assert outcomes.get("released_run_missing") == 1
        assert get_available_budget(db, tenant_id, account_id)["token_reserved"] == 0
    finally:
        db.close()


def test_recovery_is_idempotent_across_repeated_sweeps() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        reservation = reserve_budget(
            db, tenant_id=tenant_id, account_id=account_id,
            tokens=10_000, cost_usd=Decimal("0.10"), idempotency_key="k1",
        )
        db.commit()
        _expire(db, reservation.id)

        for _ in range(5):
            recover_expired(db, tenant_id=tenant_id)
            db.commit()

        state = get_available_budget(db, tenant_id, account_id)
        assert state["token_reserved"] == 0
        assert state["token_used"] == 0, "release must not be applied five times"
    finally:
        db.close()


# --------------------------------------------------------------------------
# Expired reservation whose run finished
# --------------------------------------------------------------------------

def test_an_expired_reservation_for_a_finished_run_settles_at_real_usage() -> None:
    db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
    try:
        reservation = reserve_budget(
            db, tenant_id=tenant_id, account_id=account_id, run_id=root_run_id,
            tokens=10_000, cost_usd=Decimal("0.10"), idempotency_key="k1",
        )
        db.commit()
        # The run finished and really did record usage.
        db.execute(
            "INSERT INTO model_usage(id,tenant_id,purpose,model,provider,"
            "prompt_tokens,completion_tokens,status,run_id) "
            "VALUES(?,?,?,?,?,?,?,'ok',?)",
            (
                __import__("uuid").uuid4(), tenant_id, "answer", "test-model", "test",
                4_000, 2_500, root_run_id,
            ),
        )
        db.execute("UPDATE agent_runs SET status='completed' WHERE id=?", (root_run_id,))
        db.commit()
        _expire(db, reservation.id)

        outcomes = recover_expired(db, tenant_id=tenant_id)
        db.commit()
        assert outcomes.get("settled_run_finished") == 1

        state = get_available_budget(db, tenant_id, account_id)
        assert state["token_reserved"] == 0
        assert state["token_used"] == 6_500, "settled at real usage, not the estimate"
    finally:
        db.close()


def test_an_expired_reservation_for_a_finished_run_without_usage_is_released() -> None:
    db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
    try:
        reservation = reserve_budget(
            db, tenant_id=tenant_id, account_id=account_id, run_id=root_run_id,
            tokens=10_000, cost_usd=Decimal("0.10"), idempotency_key="k1",
        )
        db.commit()
        db.execute("UPDATE agent_runs SET status='failed' WHERE id=?", (root_run_id,))
        db.commit()
        _expire(db, reservation.id)

        outcomes = recover_expired(db, tenant_id=tenant_id)
        db.commit()
        assert outcomes.get("released_run_finished_no_usage") == 1
        assert get_available_budget(db, tenant_id, account_id)["token_reserved"] == 0
    finally:
        db.close()


# --------------------------------------------------------------------------
# Unknown provider state
# --------------------------------------------------------------------------

def test_a_timeout_does_not_become_zero_cost() -> None:
    """A client timeout is not evidence the provider did nothing.

    UNKNOWN keeps the reservation on the books for reconciliation instead of
    releasing budget that may well have been spent.
    """
    db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
    try:
        reservation = reserve_budget(
            db, tenant_id=tenant_id, account_id=account_id, run_id=root_run_id,
            tokens=10_000, cost_usd=Decimal("0.10"), idempotency_key="k1",
        )
        db.commit()
        mark_unknown(db, tenant_id=tenant_id, reservation_id=reservation.id,
                     reason="provider timeout")
        db.commit()
        _expire(db, reservation.id)

        outcomes = recover_expired(db, tenant_id=tenant_id)
        db.commit()
        assert outcomes.get("left_unknown") == 1

        state = get_available_budget(db, tenant_id, account_id)
        # The budget is still held: we do not know whether it was spent.
        assert state["token_reserved"] == 10_000
    finally:
        db.close()


def test_a_live_run_keeps_its_budget() -> None:
    db, tenant_id, user_id, agent_id, root_run_id, account_id = _setup()
    try:
        reservation = reserve_budget(
            db, tenant_id=tenant_id, account_id=account_id, run_id=root_run_id,
            tokens=10_000, cost_usd=Decimal("0.10"), idempotency_key="k1",
        )
        db.commit()
        _expire(db, reservation.id)

        outcomes = recover_expired(db, tenant_id=tenant_id)
        db.commit()
        assert outcomes.get("extended_live_run") == 1
        assert get_available_budget(db, tenant_id, account_id)["token_reserved"] == 10_000
    finally:
        db.close()


# --------------------------------------------------------------------------
# Scan behaviour
# --------------------------------------------------------------------------

def test_the_scan_only_sees_expired_reserved_rows() -> None:
    db, tenant_id, _u, _a, _r, account_id = _setup()
    try:
        fresh = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                               tokens=1_000, cost_usd=0, idempotency_key="fresh")
        stale = reserve_budget(db, tenant_id=tenant_id, account_id=account_id,
                               tokens=1_000, cost_usd=0, idempotency_key="stale")
        db.commit()
        _expire(db, stale.id)

        found = scan_expired_reservations(db, tenant_id=tenant_id)
        assert [str(row["id"]) for row in found] == [stale.id]
        assert fresh.id not in {str(row["id"]) for row in found}
    finally:
        db.close()


# --------------------------------------------------------------------------
# Historical Agent version repair
# --------------------------------------------------------------------------

def test_missing_agent_versions_are_repaired_from_the_run_snapshot() -> None:
    from conftest import register_account, seed_legacy_child_without_version

    account = register_account("Version Repair Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    try:
        agent_id = seed_agent(db, tenant_id, user_id)
        root_run_id = seed_root_run(db, tenant_id, user_id, agent_id)
        version_row = db.execute(
            "SELECT id FROM agent_versions WHERE tenant_id=? AND agent_id=? "
            "ORDER BY version DESC LIMIT 1",
            (tenant_id, agent_id),
        ).fetchone()
        version_id = str(version_row["id"])

        # A child run from before version binding existed: the snapshot has the
        # answer, the column does not.
        child_id = seed_legacy_child_without_version(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            parent_run_id=root_run_id, root_run_id=root_run_id,
            step_id="legacy-step", snapshot={"agent_version_id": version_id},
        )

        result = repair_missing_agent_versions(db, tenant_id=tenant_id)
        db.commit()
        assert result["repaired"] == 1
        assert result["still_missing"] == 0

        row = db.execute(
            "SELECT agent_version_id FROM agent_runs WHERE id=?", (child_id,)
        ).fetchone()
        assert str(row["agent_version_id"]) == version_id
    finally:
        db.close()


def test_a_snapshot_without_a_version_is_left_unknown() -> None:
    """Binding it to whichever version exists today would be inventing history."""
    from conftest import register_account, seed_legacy_child_without_version

    account = register_account("Version Unknown Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    try:
        agent_id = seed_agent(db, tenant_id, user_id)
        root_run_id = seed_root_run(db, tenant_id, user_id, agent_id)
        child_id = seed_legacy_child_without_version(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            parent_run_id=root_run_id, root_run_id=root_run_id,
            step_id="legacy-step", snapshot={"model": "some-model"},
        )

        result = repair_missing_agent_versions(db, tenant_id=tenant_id)
        db.commit()
        assert result["repaired"] == 0
        assert result["unknown"] == 1
        assert result["still_missing"] == 1

        row = db.execute(
            "SELECT agent_version_id FROM agent_runs WHERE id=?", (child_id,)
        ).fetchone()
        assert row["agent_version_id"] is None
    finally:
        db.close()

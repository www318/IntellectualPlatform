"""Atomic budget reservation for delegated runs.

The problem this solves is the one a ``if spent < limit`` check cannot: three
Agents all read ``available = 1400``, all decide ``1400 >= 400``, and all spend
400. The overspend is invisible until the bill arrives.

The fix is not a Python lock — the writers are separate processes on separate
connections. It is a conditional ``UPDATE`` whose ``WHERE`` clause contains the
limit check, so PostgreSQL decides atomically whether there is room. One
statement, one winner.

Three invariants hold afterwards:

* ``token_used + token_reserved <= token_limit`` and the cost equivalent, which
  the table's CHECK constraints also enforce as a backstop.
* A child account cannot reserve past its parent. Reserving walks the account
  chain and reserves on every ancestor in the same statement.
* One idempotency key reserves exactly once. Reusing it with *different*
  parameters is a bug and is rejected rather than silently returning the old
  reservation.

Reservation, settlement and release all write ``delegation_budget_ledger``, so
the counters are rebuildable and reconcilable. The ledger governs budget
allocation only; ``cost_entries`` stays the record of real model spend.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable

from services.agent_runtime.delegation_errors import (
    DelegationBudgetError,
    DelegationLimitExceeded,
    ReservationConflict,
    ReservationStateError,
)

logger = logging.getLogger("ipx.budget_reservation")

#: How long a reservation may sit un-settled before recovery looks at it.
DEFAULT_RESERVATION_TTL_SECONDS = 900


@dataclass(frozen=True)
class Reservation:
    id: str
    tenant_id: str
    account_id: str
    run_id: str | None
    idempotency_key: str
    reserved_tokens: int
    reserved_cost_usd: Decimal
    actual_tokens: int | None
    actual_cost_usd: Decimal | None
    status: str

    @classmethod
    def from_row(cls, row: Any) -> "Reservation":
        return cls(
            id=str(row["id"]),
            tenant_id=str(row["tenant_id"]),
            account_id=str(row["account_id"]),
            run_id=str(row["run_id"]) if row["run_id"] else None,
            idempotency_key=str(row["idempotency_key"]),
            reserved_tokens=int(row["reserved_tokens"] or 0),
            reserved_cost_usd=Decimal(str(row["reserved_cost_usd"] or 0)),
            actual_tokens=int(row["actual_tokens"]) if row["actual_tokens"] is not None else None,
            actual_cost_usd=(
                Decimal(str(row["actual_cost_usd"]))
                if row["actual_cost_usd"] is not None else None
            ),
            status=str(row["status"]),
        )


def fingerprint(tokens: int, cost_usd: Decimal | float | int | None, run_id: str | None) -> str:
    """A stable hash of what was asked for.

    Reusing an idempotency key with a different fingerprint is a different
    request wearing the same key, which must be rejected rather than answered
    with the first request's reservation.
    """
    payload = json.dumps(
        {
            "tokens": int(tokens),
            "cost_usd": str(Decimal(str(cost_usd or 0))),
            "run_id": str(run_id) if run_id else "",
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


# --------------------------------------------------------------------------
# Account helpers
# --------------------------------------------------------------------------

def account_chain(db, tenant_id: str, account_id: str) -> list[dict[str, Any]]:
    """``account_id`` and every ancestor, nearest first.

    Walked before locking so the lock order can be made deterministic.
    """
    chain: list[dict[str, Any]] = []
    seen: set[str] = set()
    current: str | None = account_id
    while current and current not in seen:
        seen.add(current)
        row = db.execute(
            "SELECT id,parent_account_id,token_limit,token_used,token_reserved,"
            "cost_limit_usd,cost_used_usd,cost_reserved_usd,status "
            "FROM delegation_budget_accounts WHERE id=? AND tenant_id=?",
            (current, tenant_id),
        ).fetchone()
        if row is None:
            break
        chain.append(dict(row))
        current = str(row["parent_account_id"]) if row["parent_account_id"] else None
    return chain


def _lock_chain(db, tenant_id: str, account_ids: Iterable[str]) -> list[dict[str, Any]]:
    """Lock accounts in a deterministic order.

    Sorted by id, always. Two transactions that both need the same pair of
    accounts must acquire them in the same order or they deadlock — the classic
    A-locks-root-waits-child / B-locks-child-waits-root. Every reserve, settle
    and release goes through here, so the ordering rule has one home.
    """
    ordered = sorted(set(account_ids))
    rows: list[dict[str, Any]] = []
    for account_id in ordered:
        row = db.execute(
            "SELECT id,parent_account_id,token_limit,token_used,token_reserved,"
            "cost_limit_usd,cost_used_usd,cost_reserved_usd,status "
            "FROM delegation_budget_accounts WHERE id=? AND tenant_id=? FOR UPDATE",
            (account_id, tenant_id),
        ).fetchone()
        if row is not None:
            rows.append(dict(row))
    return rows


def get_available_budget(db, tenant_id: str, account_id: str) -> dict[str, Any]:
    """What one account can still commit, ignoring any parent ceiling.

    The parent ceiling is enforced at reserve time by walking the chain; this
    reports the account's own headroom so callers can display it.
    """
    row = db.execute(
        "SELECT token_limit,token_used,token_reserved,cost_limit_usd,cost_used_usd,"
        "cost_reserved_usd,status FROM delegation_budget_accounts WHERE id=? AND tenant_id=?",
        (account_id, tenant_id),
    ).fetchone()
    if row is None:
        raise DelegationBudgetError(f"budget account {account_id} not found")
    return {
        "account_id": account_id,
        "status": row["status"],
        "token_available": int(row["token_limit"]) - int(row["token_used"]) - int(row["token_reserved"]),
        "cost_available_usd": Decimal(str(row["cost_limit_usd"]))
        - Decimal(str(row["cost_used_usd"]))
        - Decimal(str(row["cost_reserved_usd"])),
        "token_limit": int(row["token_limit"]),
        "token_used": int(row["token_used"]),
        "token_reserved": int(row["token_reserved"]),
        "cost_limit_usd": Decimal(str(row["cost_limit_usd"])),
        "cost_used_usd": Decimal(str(row["cost_used_usd"])),
        "cost_reserved_usd": Decimal(str(row["cost_reserved_usd"])),
    }


# --------------------------------------------------------------------------
# Reservation
# --------------------------------------------------------------------------

def reserve_budget(
    db,
    *,
    tenant_id: str,
    account_id: str,
    tokens: int = 0,
    cost_usd: Decimal | float | int | None = 0,
    idempotency_key: str,
    run_id: str | None = None,
    ttl_seconds: int = DEFAULT_RESERVATION_TTL_SECONDS,
) -> Reservation:
    """Commit budget against ``account_id`` and every ancestor.

    Runs entirely inside the caller's transaction: the caller decides the
    boundary. The recommended boundary is short — reserve and create the child
    run in one transaction, then run the Agent outside it, then settle in a
    second transaction. Holding a row lock across a 30-second model call is
    how a budget system becomes a serialisation point.
    """
    tokens = int(tokens or 0)
    cost = Decimal(str(cost_usd or 0))
    if tokens < 0 or cost < 0:
        raise DelegationBudgetError("a reservation cannot be negative")
    if not idempotency_key:
        raise DelegationBudgetError("idempotency_key is required")
    expected = fingerprint(tokens, cost, run_id)

    existing = db.execute(
        "SELECT * FROM delegation_budget_reservations "
        "WHERE tenant_id=? AND account_id=? AND idempotency_key=?",
        (tenant_id, account_id, idempotency_key),
    ).fetchone()
    if existing is not None:
        if str(existing["request_fingerprint"]) != expected:
            raise ReservationConflict(
                f"idempotency key {idempotency_key} was already used with different "
                "parameters; refusing to reuse its reservation"
            )
        return Reservation.from_row(existing)

    chain = account_chain(db, tenant_id, account_id)
    if not chain:
        raise DelegationBudgetError(f"budget account {account_id} not found")
    locked = _lock_chain(db, tenant_id, [item["id"] for item in chain])

    for account in locked:
        _ensure_room(db, account, tokens, cost, tenant_id)

    # Reserve on every ancestor so the whole chain reflects the commitment.
    for account in locked:
        updated = db.execute(
            "UPDATE delegation_budget_accounts SET "
            "token_reserved = token_reserved + ?, cost_reserved_usd = cost_reserved_usd + ?, "
            "updated_at = now() "
            "WHERE id=? AND tenant_id=? AND status='active' "
            "AND token_used + token_reserved + ? <= token_limit "
            "AND cost_used_usd + cost_reserved_usd + ? <= cost_limit_usd "
            "RETURNING id",
            (tokens, str(cost), account["id"], tenant_id, tokens, str(cost)),
        ).fetchone()
        if updated is None:
            # Someone else took the room between our read and this write. The
            # conditional UPDATE is what makes this safe; the Python check above
            # only gives a better error message in the common case.
            raise DelegationLimitExceeded(
                f"budget exhausted on account {account['id']}", kind="budget",
            )

    reservation_id = str(uuid.uuid4())
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(30, int(ttl_seconds)))
    db.execute(
        "INSERT INTO delegation_budget_reservations("
        "id,tenant_id,account_id,run_id,idempotency_key,reserved_tokens,reserved_cost_usd,"
        "status,request_fingerprint,expires_at) "
        "VALUES(?,?,?,?,?,?,?,'RESERVED',?,?)",
        (
            reservation_id, tenant_id, account_id, run_id, idempotency_key,
            tokens, str(cost), expected, expires_at,
        ),
    )
    db.execute(
        "INSERT INTO delegation_budget_ledger("
        "id,tenant_id,account_id,reservation_id,entry_type,token_delta,cost_delta_usd,"
        "reference_id,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()), tenant_id, account_id, reservation_id, "reserve",
            tokens, str(cost), run_id, f"reserve:{idempotency_key}",
        ),
    )

    row = db.execute(
        "SELECT * FROM delegation_budget_reservations WHERE id=?", (reservation_id,)
    ).fetchone()
    return Reservation.from_row(row)


def _ensure_room(db, account: dict[str, Any], tokens: int, cost: Decimal, tenant_id: str) -> None:
    if account["status"] != "active":
        raise DelegationLimitExceeded(
            f"budget account {account['id']} is {account['status']}", kind="budget",
        )
    token_available = (
        int(account["token_limit"]) - int(account["token_used"]) - int(account["token_reserved"])
    )
    cost_available = (
        Decimal(str(account["cost_limit_usd"]))
        - Decimal(str(account["cost_used_usd"]))
        - Decimal(str(account["cost_reserved_usd"]))
    )
    if tokens > token_available:
        raise DelegationLimitExceeded(
            f"token budget exhausted on account {account['id']}: "
            f"{tokens} requested, {token_available} available",
            kind="budget",
        )
    if cost > cost_available:
        raise DelegationLimitExceeded(
            f"cost budget exhausted on account {account['id']}: "
            f"{cost} requested, {cost_available} available",
            kind="budget",
        )


# --------------------------------------------------------------------------
# Settlement and release
# --------------------------------------------------------------------------

def settle_budget(
    db,
    *,
    tenant_id: str,
    reservation_id: str,
    actual_tokens: int | None = None,
    actual_cost_usd: Decimal | float | int | None = None,
) -> Reservation:
    """Convert a reservation into real usage.

    Settling is idempotent: a second call returns the already-settled
    reservation without moving the counters again.

    When the real usage exceeds what was reserved, the excess is still booked.
    Refusing to settle would hide a cost that has already been incurred — the
    honest record is to book it, mark the overage, and let the next reservation
    fail because the budget is genuinely gone.
    """
    row = _lock_reservation(db, tenant_id, reservation_id)
    reservation = Reservation.from_row(row)

    if reservation.status == "SETTLED":
        return reservation
    # UNKNOWN reservations can be settled after reconciliation determines the
    # real usage. A provider timeout is not evidence that nothing happened.
    if reservation.status not in ("RESERVED", "UNKNOWN"):
        raise ReservationStateError(
            f"reservation {reservation_id} is {reservation.status}, not RESERVED or UNKNOWN"
        )

    tokens = int(actual_tokens if actual_tokens is not None else reservation.reserved_tokens)
    cost = Decimal(
        str(actual_cost_usd if actual_cost_usd is not None else reservation.reserved_cost_usd)
    )
    if tokens < 0 or cost < 0:
        raise DelegationBudgetError("actual usage cannot be negative")

    chain = account_chain(db, tenant_id, reservation.account_id)
    locked = _lock_chain(db, tenant_id, [item["id"] for item in chain])

    delta_tokens = tokens - reservation.reserved_tokens
    delta_cost = cost - reservation.reserved_cost_usd

    for account in locked:
        # Move the reserved amount back out and the real amount in, in one
        # statement so no intermediate state can trip the CHECK constraint.
        db.execute(
            "UPDATE delegation_budget_accounts SET "
            "token_reserved = GREATEST(0, token_reserved - ?), "
            "cost_reserved_usd = GREATEST(0, cost_reserved_usd - ?), "
            "token_used = token_used + ?, cost_used_usd = cost_used_usd + ?, "
            "updated_at = now() WHERE id=? AND tenant_id=?",
            (
                reservation.reserved_tokens, str(reservation.reserved_cost_usd),
                tokens, str(cost), account["id"], tenant_id,
            ),
        )

    db.execute(
        "UPDATE delegation_budget_reservations SET "
        "status='SETTLED', actual_tokens=?, actual_cost_usd=?, settled_at=now() "
        "WHERE id=? AND tenant_id=?",
        (tokens, str(cost), reservation_id, tenant_id),
    )
    db.execute(
        "INSERT INTO delegation_budget_ledger("
        "id,tenant_id,account_id,reservation_id,entry_type,token_delta,cost_delta_usd,"
        "reference_id,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()), tenant_id, reservation.account_id, reservation_id, "settle",
            tokens, str(cost), reservation.run_id, f"settle:{reservation_id}",
        ),
    )
    if delta_tokens > 0 or delta_cost > 0:
        db.execute(
            "INSERT INTO delegation_budget_ledger("
            "id,tenant_id,account_id,reservation_id,entry_type,token_delta,cost_delta_usd,"
            "reference_id,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()), tenant_id, reservation.account_id, reservation_id, "overage",
                int(delta_tokens), str(delta_cost), reservation.run_id,
                f"overage:{reservation_id}",
            ),
        )
        logger.warning(
            "reservation %s exceeded its estimate by %s tokens / %s",
            reservation_id, delta_tokens, delta_cost,
        )

    updated = db.execute(
        "SELECT * FROM delegation_budget_reservations WHERE id=?", (reservation_id,)
    ).fetchone()
    return Reservation.from_row(updated)


def release_budget(
    db,
    *, tenant_id: str, reservation_id: str, reason: str = "released",
) -> Reservation:
    """Give back a reservation that produced no usage.

    Idempotent, like settle. Only a RESERVED row can be released: a SETTLED row
    already recorded real usage and releasing it would erase a cost.
    """
    row = _lock_reservation(db, tenant_id, reservation_id)
    reservation = Reservation.from_row(row)
    if reservation.status in {"RELEASED", "EXPIRED"}:
        return reservation
    if reservation.status != "RESERVED":
        raise ReservationStateError(
            f"reservation {reservation_id} is {reservation.status}, not RESERVED"
        )

    chain = account_chain(db, tenant_id, reservation.account_id)
    locked = _lock_chain(db, tenant_id, [item["id"] for item in chain])
    for account in locked:
        db.execute(
            "UPDATE delegation_budget_accounts SET "
            "token_reserved = GREATEST(0, token_reserved - ?), "
            "cost_reserved_usd = GREATEST(0, cost_reserved_usd - ?), "
            "updated_at = now() WHERE id=? AND tenant_id=?",
            (
                reservation.reserved_tokens, str(reservation.reserved_cost_usd),
                account["id"], tenant_id,
            ),
        )

    db.execute(
        "UPDATE delegation_budget_reservations SET status='RELEASED', settled_at=now() "
        "WHERE id=? AND tenant_id=?",
        (reservation_id, tenant_id),
    )
    db.execute(
        "INSERT INTO delegation_budget_ledger("
        "id,tenant_id,account_id,reservation_id,entry_type,token_delta,cost_delta_usd,"
        "reference_id,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()), tenant_id, reservation.account_id, reservation_id, "release",
            -int(reservation.reserved_tokens), str(-reservation.reserved_cost_usd),
            reason, f"release:{reservation_id}",
        ),
    )
    updated = db.execute(
        "SELECT * FROM delegation_budget_reservations WHERE id=?", (reservation_id,)
    ).fetchone()
    return Reservation.from_row(updated)


def mark_unknown(db, *, tenant_id: str, reservation_id: str, reason: str = "") -> Reservation:
    """Flag a reservation whose real outcome the provider has not told us.

    A client timeout is not evidence that the provider did nothing. Treating it
    as zero cost is how real spend goes missing. UNKNOWN keeps the reservation
    on the books for reconciliation instead of lying about it.
    """
    row = _lock_reservation(db, tenant_id, reservation_id)
    reservation = Reservation.from_row(row)
    if reservation.status != "RESERVED":
        return reservation
    db.execute(
        "UPDATE delegation_budget_reservations SET status='UNKNOWN' WHERE id=? AND tenant_id=?",
        (reservation_id, tenant_id),
    )
    db.execute(
        "INSERT INTO delegation_budget_ledger("
        "id,tenant_id,account_id,reservation_id,entry_type,token_delta,cost_delta_usd,"
        "reference_id,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()), tenant_id, reservation.account_id, reservation_id, "adjust",
            0, "0", reason or "provider state unknown", f"unknown:{reservation_id}",
        ),
    )
    updated = db.execute(
        "SELECT * FROM delegation_budget_reservations WHERE id=?", (reservation_id,)
    ).fetchone()
    return Reservation.from_row(updated)


def _lock_reservation(db, tenant_id: str, reservation_id: str):
    row = db.execute(
        "SELECT * FROM delegation_budget_reservations WHERE id=? AND tenant_id=? FOR UPDATE",
        (reservation_id, tenant_id),
    ).fetchone()
    if row is None:
        raise DelegationBudgetError(f"reservation {reservation_id} not found")
    return row


# --------------------------------------------------------------------------
# Reconciliation
# --------------------------------------------------------------------------

def reconcile_budget(db, *, tenant_id: str, account_id: str) -> dict[str, Any]:
    """Compare the account counters against the ledger that produced them.

    The counters are a materialisation of the ledger. If they disagree, the
    ledger wins and this says so, instead of letting a drift become permanent.
    """
    account = db.execute(
        "SELECT token_used,token_reserved,cost_used_usd,cost_reserved_usd "
        "FROM delegation_budget_accounts WHERE id=? AND tenant_id=?",
        (account_id, tenant_id),
    ).fetchone()
    if account is None:
        raise DelegationBudgetError(f"budget account {account_id} not found")

    totals = db.execute(
        "SELECT "
        "COALESCE(SUM(CASE WHEN entry_type IN ('settle','overage') THEN token_delta ELSE 0 END),0) AS used, "
        "COALESCE(SUM(CASE WHEN entry_type='reserve' THEN token_delta ELSE 0 END),0) AS reserved, "
        "COALESCE(SUM(CASE WHEN entry_type IN ('settle','overage') THEN cost_delta_usd ELSE 0 END),0) AS used_usd, "
        "COALESCE(SUM(CASE WHEN entry_type='reserve' THEN cost_delta_usd ELSE 0 END),0) AS reserved_usd "
        "FROM delegation_budget_ledger WHERE tenant_id=? AND account_id=?",
        (tenant_id, account_id),
    ).fetchone()

    # Reservations still open are what the reserved counter should equal.
    open_rows = db.execute(
        "SELECT COALESCE(SUM(reserved_tokens),0) AS tokens, "
        "COALESCE(SUM(reserved_cost_usd),0) AS cost "
        "FROM delegation_budget_reservations "
        "WHERE tenant_id=? AND account_id=? AND status='RESERVED'",
        (tenant_id, account_id),
    ).fetchone()
    open_tokens = int(open_rows["tokens"] or 0)
    open_cost = Decimal(str(open_rows["cost"] or 0))

    settled_rows = db.execute(
        "SELECT COALESCE(SUM(COALESCE(actual_tokens, reserved_tokens)),0) AS tokens, "
        "COALESCE(SUM(COALESCE(actual_cost_usd, reserved_cost_usd)),0) AS cost "
        "FROM delegation_budget_reservations "
        "WHERE tenant_id=? AND account_id=? AND status='SETTLED'",
        (tenant_id, account_id),
    ).fetchone()
    settled_tokens = int(settled_rows["tokens"] or 0)
    settled_cost = Decimal(str(settled_rows["cost"] or 0))

    return {
        "account_id": account_id,
        "counter_token_used": int(account["token_used"]),
        "counter_token_reserved": int(account["token_reserved"]),
        "counter_cost_used_usd": Decimal(str(account["cost_used_usd"])),
        "counter_cost_reserved_usd": Decimal(str(account["cost_reserved_usd"])),
        "ledger_token_used": int(totals["used"] or 0),
        "ledger_token_reserved_delta": int(totals["reserved"] or 0),
        "open_reservation_tokens": open_tokens,
        "open_reservation_cost_usd": open_cost,
        "settled_reservation_tokens": settled_tokens,
        "settled_reservation_cost_usd": settled_cost,
        "token_consistent": int(account["token_used"]) == settled_tokens
        and int(account["token_reserved"]) == open_tokens,
        "cost_consistent": Decimal(str(account["cost_used_usd"])) == settled_cost
        and Decimal(str(account["cost_reserved_usd"])) == open_cost,
    }


__all__ = [
    "Reservation",
    "reserve_budget",
    "settle_budget",
    "release_budget",
    "mark_unknown",
    "get_available_budget",
    "reconcile_budget",
    "account_chain",
    "fingerprint",
    "DEFAULT_RESERVATION_TTL_SECONDS",
]

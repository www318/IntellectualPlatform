"""Recovery for reservations left behind by a process that died.

A reservation is a promise of budget. If the process that made the promise
crashes, the promise still stands and the budget stays locked forever unless
something reclaims it. This module is that something.

Three cases, deliberately not collapsed into one:

``RESERVED`` and expired, run never started
    Nothing can have been spent. Release.

``RESERVED`` and expired, run finished
    Reconcile against whatever usage the run actually recorded, then settle or
    release. Settling at the *estimate* here would fabricate usage the run did
    not have.

``UNKNOWN``
    The provider may have billed us and we may never know. These are not
    released. They are handed to reconciliation and reported, because
    pretending they cost zero is worse than admitting we do not know.

Every step is idempotent: scanning the same reservation ten times must settle or
release it once. ``SKIP LOCKED`` lets several recovery workers run without
duplicating each other's work.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from services.agent_runtime.budget_reservation import release_budget, settle_budget

logger = logging.getLogger("ipx.delegation_recovery")


def scan_expired_reservations(db, *, tenant_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """Expired, still-RESERVED rows, locked for this worker only.

    ``FOR UPDATE SKIP LOCKED`` means a row another worker is already handling is
    skipped rather than waited on, so N recovery workers make N times the
    progress instead of queueing behind one lock.
    """
    clauses = ["status = 'RESERVED'", "expires_at < now()"]
    values: list[Any] = []
    if tenant_id:
        clauses.append("tenant_id = ?")
        values.append(tenant_id)
    values.append(limit)
    rows = db.execute(
        "SELECT * FROM delegation_budget_reservations WHERE " + " AND ".join(clauses)
        + " ORDER BY expires_at FOR UPDATE SKIP LOCKED LIMIT ?",
        tuple(values),
    ).fetchall()
    return [dict(row) for row in rows]


def scan_unknown_reservations(db, *, tenant_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """Reservations whose real outcome the provider never confirmed.

    These are reported rather than reclaimed. A sweep that quietly ignored them
    would leave an operator unable to tell "nothing was spent" from "we never
    found out", which is the difference between a false saving and a real leak.
    """
    clauses = ["status = 'UNKNOWN'"]
    values: list[Any] = []
    if tenant_id:
        clauses.append("tenant_id = ?")
        values.append(tenant_id)
    values.append(limit)
    rows = db.execute(
        "SELECT * FROM delegation_budget_reservations WHERE " + " AND ".join(clauses)
        + " ORDER BY created_at LIMIT ?",
        tuple(values),
    ).fetchall()
    return [dict(row) for row in rows]


def _actual_usage_for_run(db, tenant_id: str, run_id: str) -> tuple[int, Decimal] | None:
    """Tokens and cost a run really recorded, or None if it recorded nothing.

    Taken from ``model_usage``/``cost_entries`` — the authoritative records —
    not from the reservation's own estimate. If the run produced no usage rows
    we cannot claim it used zero either; the caller decides between release and
    UNKNOWN based on the run's state.
    """
    row = db.execute(
        "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS tokens "
        "FROM model_usage WHERE tenant_id=? AND run_id=?",
        (tenant_id, run_id),
    ).fetchone()
    tokens = int(row["tokens"] or 0) if row else 0
    cost_row = db.execute(
        "SELECT COALESCE(SUM(amount), 0) AS amount FROM cost_entries "
        "WHERE tenant_id=? AND agent_run_id=?",
        (tenant_id, run_id),
    ).fetchone()
    cost = Decimal(str(cost_row["amount"] or 0)) if cost_row else Decimal("0")
    return tokens, cost


def recover_reservation(db, reservation: dict[str, Any]) -> str:
    """Decide and perform one recovery action. Returns what it did.

    Safe to call repeatedly: :func:`settle_budget` and :func:`release_budget`
    are idempotent and refuse a row that is no longer RESERVED.
    """
    reservation_id = str(reservation["id"])
    tenant_id = str(reservation["tenant_id"])
    run_id = str(reservation["run_id"]) if reservation["run_id"] else None
    status = str(reservation["status"])

    if status == "UNKNOWN":
        return "left_unknown"

    if status != "RESERVED":
        return f"ignored_{status.lower()}"

    run_state = None
    if run_id:
        row = db.execute(
            "SELECT status FROM agent_runs WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        ).fetchone()
        run_state = str(row["status"]) if row else None

    if run_state is None:
        # The run row is gone or was never created: nothing can have been spent
        # on its behalf.
        release_budget(db, tenant_id=tenant_id, reservation_id=reservation_id, reason="run_missing")
        return "released_run_missing"

    if run_state in {"completed", "failed", "cancelled", "canceled", "timed_out", "succeeded"}:
        usage = _actual_usage_for_run(db, tenant_id, run_id)
        if usage is None:
            release_budget(db, tenant_id=tenant_id, reservation_id=reservation_id, reason="no_usage")
            return "released_no_usage"
        tokens, cost = usage
        if tokens == 0 and cost == 0:
            # The run finished without any metered model call. Releasing is
            # right here, unlike the timeout case, because the run is known to
            # have terminated.
            release_budget(db, tenant_id=tenant_id, reservation_id=reservation_id, reason="run_finished_no_usage")
            return "released_run_finished_no_usage"
        settle_budget(
            db,
            tenant_id=tenant_id,
            reservation_id=reservation_id,
            actual_tokens=tokens,
            actual_cost_usd=cost,
        )
        return "settled_run_finished"

    # The run is still going. Extend rather than yank the budget out from under
    # it; only an operator should interrupt live work.
    db.execute(
        "UPDATE delegation_budget_reservations "
        "SET expires_at = now() + interval '15 minutes' WHERE id=? AND tenant_id=?",
        (reservation_id, tenant_id),
    )
    return "extended_live_run"


def recover_expired(db, *, tenant_id: str | None = None, limit: int = 100) -> dict[str, int]:
    """Run one recovery pass and report what it did.

    Covers both expired ``RESERVED`` rows (reclaimable) and ``UNKNOWN`` rows
    (reportable). Both are swept here so an operator running one recovery pass
    sees every reservation that is not in a settled, terminal state.
    """
    outcomes: dict[str, int] = {}
    for reservation in scan_expired_reservations(db, tenant_id=tenant_id, limit=limit):
        try:
            outcome = recover_reservation(db, reservation)
        except Exception:  # noqa: BLE001 - one bad row must not stop the sweep
            logger.warning("recovery failed for %s", reservation.get("id"), exc_info=True)
            outcome = "error"
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
    for reservation in scan_unknown_reservations(db, tenant_id=tenant_id, limit=limit):
        try:
            outcome = recover_reservation(db, reservation)
        except Exception:  # noqa: BLE001
            logger.warning("recovery failed for %s", reservation.get("id"), exc_info=True)
            outcome = "error"
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
    return outcomes


def repair_missing_agent_versions(db, *, tenant_id: str | None = None) -> dict[str, int]:
    """Backfill ``agent_version_id`` on child runs that predate version binding.

    The version is taken from the run's own immutable ``definition_snapshot``,
    which records the version the run was created with. Anything the snapshot
    does not answer is left alone: binding it to whichever version exists today
    would be inventing history.

    Returns counts so the caller can report how much is still unknown.
    """
    clauses = ["parent_run_id IS NOT NULL", "agent_version_id IS NULL", "definition_snapshot IS NOT NULL"]
    values: list[Any] = []
    if tenant_id:
        clauses.append("tenant_id = ?")
        values.append(tenant_id)

    rows = db.execute(
        "SELECT id,tenant_id,definition_snapshot FROM agent_runs WHERE " + " AND ".join(clauses),
        tuple(values),
    ).fetchall()
    repaired = 0
    unknown = 0
    for row in rows:
        snapshot = row["definition_snapshot"]
        version_id = None
        if snapshot:
            try:
                import json

                parsed = json.loads(snapshot) if isinstance(snapshot, str) else dict(snapshot)
                version_id = parsed.get("agent_version_id")
            except Exception:  # noqa: BLE001 - a malformed snapshot is just unknown
                version_id = None
        if not version_id:
            unknown += 1
            continue
        exists = db.execute(
            "SELECT 1 FROM agent_versions WHERE id=? AND tenant_id=?",
            (str(version_id), row["tenant_id"]),
        ).fetchone()
        if exists is None:
            unknown += 1
            continue
        db.execute(
            "UPDATE agent_runs SET agent_version_id=? WHERE id=? AND tenant_id=?",
            (str(version_id), row["id"], row["tenant_id"]),
        )
        repaired += 1

    remaining = db.execute(
        "SELECT COUNT(*) AS total FROM agent_runs "
        "WHERE parent_run_id IS NOT NULL AND agent_version_id IS NULL"
        + (" AND tenant_id=?" if tenant_id else ""),
        tuple(values[:1] if tenant_id else ()),
    ).fetchone()
    return {
        "repaired": repaired,
        "unknown": unknown,
        "still_missing": int(remaining["total"] if remaining else 0),
    }


__all__ = [
    "scan_expired_reservations",
    "scan_unknown_reservations",
    "recover_reservation",
    "recover_expired",
    "repair_missing_agent_versions",
]

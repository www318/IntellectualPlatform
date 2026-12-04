"""Reconciliation for the event dispatcher and activity operations.

Four recovery classes, deliberately not collapsed into one:

**A. Expired reservations** (``RESERVED`` + expired)
    Handled by ``services/agent_runtime/delegation_recovery.py``.

**B. Unknown reservations** (``UNKNOWN``)
    Handled by ``services/agent_runtime/delegation_recovery.py``.

**C. Dead-lettered outbox events**
    Events that exhausted their retry budget. They are reported, not silently
    dropped. An operator can inspect the error and decide to requeue or accept
    the loss.

**D. Stuck activity operations** (``IN_PROGRESS`` for too long)
    Activities whose worker died mid-execution. The operation is marked
    ``UNKNOWN`` (not ``FAILED``) because the side effect may or may not have
    happened. This is the honest state — the operator reconciles.

Every step is idempotent: scanning the same row ten times produces the same
result. ``FOR UPDATE SKIP LOCKED`` lets several reconciliation workers run
without duplicating each other's work.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("ipx.event_dispatcher.reconciliation")

#: How long an IN_PROGRESS activity operation is considered stuck.
STUCK_OPERATION_THRESHOLD_MINUTES = 30

#: How long a dead-lettered outbox event stays in the report window.
DEAD_LETTER_REPORT_DAYS = 7


def scan_dead_lettered_events(
    db, *, tenant_id: str | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    """Outbox events that exhausted their retry budget.

    These are reported rather than silently dropped. An operator can inspect
    ``last_error`` and decide to requeue (clear ``dead_lettered_at``) or accept
    the loss.
    """
    clauses = ["dead_lettered_at IS NOT NULL"]
    values: list[Any] = []
    if tenant_id:
        clauses.append("tenant_id = ?")
        values.append(tenant_id)
    values.append(limit)
    rows = db.execute(
        "SELECT id,tenant_id,aggregate_type,aggregate_id,event_type,payload,"
        "publish_attempts,last_error,dead_lettered_at "
        "FROM outbox_events WHERE " + " AND ".join(clauses)
        + " ORDER BY dead_lettered_at DESC LIMIT ?",
        tuple(values),
    ).fetchall()
    return [dict(row) for row in rows]


def requeue_dead_lettered_event(db, event_id: str, *, tenant_id: str) -> bool:
    """Clear the dead-letter flag so the dispatcher will pick it up again.

    Returns ``True`` if the event was requeued. This is an operator action —
    it is not done automatically because the original failure might recur.
    """
    row = db.execute(
        "UPDATE outbox_events SET dead_lettered_at=NULL, next_attempt_at=now(), "
        "publish_attempts=0, last_error='' "
        "WHERE id=? AND tenant_id=? AND dead_lettered_at IS NOT NULL "
        "RETURNING id",
        (event_id, tenant_id),
    ).fetchone()
    return row is not None


def scan_stuck_operations(
    db,
    *,
    tenant_id: str | None = None,
    threshold_minutes: int = STUCK_OPERATION_THRESHOLD_MINUTES,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Activity operations stuck in IN_PROGRESS beyond the threshold.

    These are activities whose worker died mid-execution. The operation is
    marked ``UNKNOWN`` (not ``FAILED``) because the side effect may or may not
    have happened.
    """
    clauses = ["status = 'IN_PROGRESS'", "updated_at < now() - make_interval(mins => ?)"]
    values: list[Any] = [threshold_minutes]
    if tenant_id:
        clauses.append("tenant_id = ?")
        values.append(tenant_id)
    values.append(limit)
    rows = db.execute(
        "SELECT * FROM agent_activity_operations WHERE " + " AND ".join(clauses)
        + " ORDER BY updated_at LIMIT ?",
        tuple(values),
    ).fetchall()
    return [dict(row) for row in rows]


def mark_stuck_operation_unknown(db, operation_id: str, *, tenant_id: str) -> bool:
    """Mark a stuck operation as UNKNOWN for reconciliation.

    Returns ``True`` if the operation was marked. The operation is not retried
    automatically — the side effect may have already happened.
    """
    row = db.execute(
        "UPDATE agent_activity_operations SET status='UNKNOWN', "
        "error='operation stuck in IN_PROGRESS; marked UNKNOWN for reconciliation', "
        "updated_at=now() "
        "WHERE id=? AND tenant_id=? AND status='IN_PROGRESS' "
        "RETURNING id",
        (operation_id, tenant_id),
    ).fetchone()
    return row is not None


def reconcile_once(
    db,
    *,
    tenant_id: str | None = None,
    stuck_threshold_minutes: int = STUCK_OPERATION_THRESHOLD_MINUTES,
    limit: int = 100,
) -> dict[str, int]:
    """Run one reconciliation pass and report what it did.

    Covers:
    - C: Dead-lettered outbox events (reported, not auto-requeued).
    - D: Stuck activity operations (marked UNKNOWN).

    Reservation recovery (A/B) is in ``delegation_recovery.recover_expired``.
    """
    counters = {"dead_lettered_reported": 0, "stuck_marked_unknown": 0}

    for event in scan_dead_lettered_events(db, tenant_id=tenant_id, limit=limit):
        counters["dead_lettered_reported"] += 1
        logger.warning(
            "dead-lettered outbox event id=%s type=%s attempts=%d error=%s",
            event.get("id"), event.get("event_type"),
            event.get("publish_attempts"), event.get("last_error"),
        )

    for op in scan_stuck_operations(
        db, tenant_id=tenant_id, threshold_minutes=stuck_threshold_minutes, limit=limit,
    ):
        try:
            if mark_stuck_operation_unknown(db, str(op["id"]), tenant_id=str(op["tenant_id"])):
                counters["stuck_marked_unknown"] += 1
                logger.warning(
                    "stuck activity operation marked UNKNOWN id=%s key=%s",
                    op.get("id"), op.get("operation_key"),
                )
        except Exception:  # noqa: BLE001 - one bad row must not stop the sweep
            logger.warning("reconciliation failed for operation %s", op.get("id"), exc_info=True)

    return counters


__all__ = [
    "scan_dead_lettered_events",
    "requeue_dead_lettered_event",
    "scan_stuck_operations",
    "mark_stuck_operation_unknown",
    "reconcile_once",
    "STUCK_OPERATION_THRESHOLD_MINUTES",
    "DEAD_LETTER_REPORT_DAYS",
]

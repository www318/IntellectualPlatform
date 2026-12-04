"""Team-level reconciliation worker.

Checks for inconsistencies between PostgreSQL business state and Temporal
execution state. Uses idempotent operations; never blindly re-executes
write operations when external side effects are uncertain.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("ipx.team.reconciliation")


def scan_stuck_team_runs(
    db, *, tenant_id: str | None = None, threshold_minutes: int = 30, limit: int = 50
) -> list[dict[str, Any]]:
    """Team Runs stuck in non-terminal states for too long."""
    clauses = [
        "status NOT IN ('SUCCEEDED','FAILED','CANCELLED','COMPLETED')",
        "started_at < now() - make_interval(mins => ?)",
    ]
    values: list[Any] = [threshold_minutes]
    if tenant_id:
        clauses.append("tenant_id = ?")
        values.append(tenant_id)
    values.append(limit)
    rows = db.execute(
        "SELECT id,tenant_id,team_id,team_version_id,status,started_at "
        "FROM agent_team_runs WHERE " + " AND ".join(clauses)
        + " ORDER BY started_at LIMIT ?",
        tuple(values),
    ).fetchall()
    return [dict(r) for r in rows]


def scan_stuck_team_tasks(
    db, *, tenant_id: str | None = None, threshold_minutes: int = 30, limit: int = 50
) -> list[dict[str, Any]]:
    """Team Tasks stuck in RUNNING for too long."""
    clauses = [
        "status = 'RUNNING'",
        "started_at < now() - make_interval(mins => ?)",
    ]
    values: list[Any] = [threshold_minutes]
    if tenant_id:
        clauses.append("tenant_id = ?")
        values.append(tenant_id)
    values.append(limit)
    rows = db.execute(
        "SELECT id,tenant_id,team_run_id,task_key,status,started_at,attempt_number "
        "FROM agent_team_tasks WHERE " + " AND ".join(clauses)
        + " ORDER BY started_at LIMIT ?",
        tuple(values),
    ).fetchall()
    return [dict(r) for r in rows]


def scan_pending_approvals(
    db, *, tenant_id: str | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    """Approvals pending for too long."""
    clauses = ["status = 'pending'", "created_at < now() - interval '1 hour'"]
    values: list[Any] = []
    if tenant_id:
        clauses.append("tenant_id = ?")
        values.append(tenant_id)
    values.append(limit)
    rows = db.execute(
        "SELECT id,tenant_id,team_run_id,team_task_id,status,created_at "
        "FROM agent_team_approvals WHERE " + " AND ".join(clauses)
        + " ORDER BY created_at LIMIT ?",
        tuple(values),
    ).fetchall()
    return [dict(r) for r in rows]


def reconcile_once(
    db,
    *,
    tenant_id: str | None = None,
    stuck_threshold_minutes: int = 30,
    limit: int = 50,
) -> dict[str, int]:
    """Run one reconciliation pass. Reports findings; does not auto-fix.

    Returns counters for monitoring. Actual recovery actions require
    explicit operator decisions (except idempotent cleanup).
    """
    counters = {
        "stuck_team_runs": 0,
        "stuck_team_tasks": 0,
        "pending_approvals": 0,
    }

    for run in scan_stuck_team_runs(db, tenant_id=tenant_id, threshold_minutes=stuck_threshold_minutes, limit=limit):
        counters["stuck_team_runs"] += 1
        logger.warning(
            "stuck team run id=%s state=%s started_at=%s",
            run.get("id"), run.get("state"), run.get("started_at"),
        )

    for task in scan_stuck_team_tasks(db, tenant_id=tenant_id, threshold_minutes=stuck_threshold_minutes, limit=limit):
        counters["stuck_team_tasks"] += 1
        logger.warning(
            "stuck team task id=%s key=%s attempt=%s",
            task.get("id"), task.get("task_key"), task.get("attempt_number"),
        )

    for approval in scan_pending_approvals(db, tenant_id=tenant_id, limit=limit):
        counters["pending_approvals"] += 1
        logger.warning(
            "pending approval id=%s team_run=%s",
            approval.get("id"), approval.get("team_run_id"),
        )

    return counters

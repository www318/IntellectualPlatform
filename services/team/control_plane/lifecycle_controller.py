"""Team Run lifecycle controller.

Provides pause/resume/cancel semantics:
- PAUSE: stop dispatching new tasks; running tasks reach safe checkpoints.
- CANCEL: cancel unfinished work; settle budget; preserve completed results.
- RESUME: continue from checkpoint; never re-generate TeamVersion.

All operations go through state transitions and write audit events.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from .states import TeamRunAction, TeamRunState
from .transitions import InvalidTransition, transition_team_run

logger = logging.getLogger("ipx.team.lifecycle")


class LifecycleError(Exception):
    """Lifecycle operation failed."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def request_pause(
    db,
    *,
    tenant_id: str,
    team_run_id: str,
    reason: str = "",
    actor: str = "",
) -> dict[str, Any]:
    """Request pause. Transitions RUNNING → PAUSING."""
    row = db.execute(
        "SELECT state FROM agent_team_runs WHERE id=? AND tenant_id=?",
        (team_run_id, tenant_id),
    ).fetchone()
    if row is None:
        raise LifecycleError(f"Team Run {team_run_id} not found")

    current = TeamRunState(str(row["state"]))
    new_state = transition_team_run(current, TeamRunAction.PAUSE)

    db.execute(
        "UPDATE agent_team_runs SET state=?, pause_reason=? WHERE id=? AND tenant_id=?",
        (new_state.value, reason[:500], team_run_id, tenant_id),
    )
    _write_event(db, tenant_id, team_run_id, "team.run.pause_requested", {"reason": reason, "actor": actor})
    return {"state": new_state.value}


def complete_pause(
    db,
    *,
    tenant_id: str,
    team_run_id: str,
    checkpoint_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Complete pause. Transitions PAUSING → PAUSED with checkpoint."""
    row = db.execute(
        "SELECT state FROM agent_team_runs WHERE id=? AND tenant_id=?",
        (team_run_id, tenant_id),
    ).fetchone()
    if row is None:
        raise LifecycleError(f"Team Run {team_run_id} not found")

    current = TeamRunState(str(row["state"]))
    new_state = transition_team_run(current, TeamRunAction.COMPLETE_PAUSING)

    import json
    db.execute(
        "UPDATE agent_team_runs SET state=?, checkpoint_data=?::jsonb WHERE id=? AND tenant_id=?",
        (
            new_state.value,
            json.dumps(checkpoint_data or {}, ensure_ascii=False, default=str),
            team_run_id, tenant_id,
        ),
    )
    _write_event(db, tenant_id, team_run_id, "team.run.paused", {"checkpoint": bool(checkpoint_data)})
    return {"state": new_state.value}


def resume(
    db,
    *,
    tenant_id: str,
    team_run_id: str,
    actor: str = "",
) -> dict[str, Any]:
    """Resume from pause. Transitions PAUSED → RESUMING."""
    row = db.execute(
        "SELECT state FROM agent_team_runs WHERE id=? AND tenant_id=?",
        (team_run_id, tenant_id),
    ).fetchone()
    if row is None:
        raise LifecycleError(f"Team Run {team_run_id} not found")

    current = TeamRunState(str(row["state"]))
    new_state = transition_team_run(current, TeamRunAction.RESUME)

    db.execute(
        "UPDATE agent_team_runs SET state=?, resumed_at=? WHERE id=? AND tenant_id=?",
        (new_state.value, _now(), team_run_id, tenant_id),
    )
    _write_event(db, tenant_id, team_run_id, "team.run.resumed", {"actor": actor})
    return {"state": new_state.value}


def complete_resume(
    db,
    *,
    tenant_id: str,
    team_run_id: str,
) -> dict[str, Any]:
    """Complete resume. Transitions RESUMING → RUNNING."""
    row = db.execute(
        "SELECT state FROM agent_team_runs WHERE id=? AND tenant_id=?",
        (team_run_id, tenant_id),
    ).fetchone()
    if row is None:
        raise LifecycleError(f"Team Run {team_run_id} not found")

    current = TeamRunState(str(row["state"]))
    new_state = transition_team_run(current, TeamRunAction.COMPLETE_RESUMING)

    db.execute(
        "UPDATE agent_team_runs SET state=? WHERE id=? AND tenant_id=?",
        (new_state.value, team_run_id, tenant_id),
    )
    _write_event(db, tenant_id, team_run_id, "team.run.running", {})
    return {"state": new_state.value}


def cancel(
    db,
    *,
    tenant_id: str,
    team_run_id: str,
    reason: str = "",
    actor: str = "",
) -> dict[str, Any]:
    """Cancel a team run. Preserves completed tasks, settles budget."""
    row = db.execute(
        "SELECT state FROM agent_team_runs WHERE id=? AND tenant_id=?",
        (team_run_id, tenant_id),
    ).fetchone()
    if row is None:
        raise LifecycleError(f"Team Run {team_run_id} not found")

    current = TeamRunState(str(row["state"]))
    new_state = transition_team_run(current, TeamRunAction.CANCEL)

    db.execute(
        "UPDATE agent_team_runs SET state=?, completed_at=?, error=? WHERE id=? AND tenant_id=?",
        (new_state.value, _now(), reason[:1000], team_run_id, tenant_id),
    )

    # Cancel non-terminal tasks
    db.execute(
        "UPDATE agent_team_tasks SET state='CANCELLED', completed_at=? "
        "WHERE team_run_id=? AND tenant_id=? AND state NOT IN ('SUCCEEDED','FAILED','CANCELLED')",
        (_now(), team_run_id, tenant_id),
    )

    _write_event(db, tenant_id, team_run_id, "team.run.cancelled", {"reason": reason, "actor": actor})
    return {"state": new_state.value}


def _write_event(
    db,
    tenant_id: str,
    team_run_id: str,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    """Write a lifecycle event. Never raises."""
    try:
        import json
        db.execute(
            "INSERT INTO agent_team_events(id,tenant_id,team_run_id,event_type,payload) "
            "VALUES(?,?,?,?,?::jsonb)",
            (
                str(uuid.uuid4()), tenant_id, team_run_id,
                event_type, json.dumps(payload, ensure_ascii=False, default=str),
            ),
        )
    except Exception:
        logger.debug("event write failed (non-fatal)", exc_info=True)

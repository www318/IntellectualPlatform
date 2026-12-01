"""Trace and span read model.

The projection is written by :mod:`services.api.execution_events` as a
best-effort side effect of persisting run events; this router only reads it.
Trace/span ids are opaque strings (OpenTelemetry-style), never tenant-visible
business keys, so lookups are always scoped by tenant + trace.
"""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException

from services.api.database import get_db
from services.api.security import current_user

router = APIRouter()


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.isoformat()
    return str(value)


def _trace(row) -> dict:
    return {
        "id": row["id"],
        "execution_id": row["execution_id"],
        "trace_id": row["trace_id"],
        "root_span_id": row["root_span_id"],
        "status": row["status"],
        "started_at": _iso(row["started_at"]),
        "completed_at": _iso(row["completed_at"]),
        "created_at": _iso(row["created_at"]),
    }


def _span(row) -> dict:
    return {
        "id": row["id"],
        "trace_id": row["trace_id"],
        "span_id": row["span_id"],
        "parent_span_id": row["parent_span_id"],
        "run_id": row["run_id"],
        "span_type": row["span_type"],
        "name": row["name"],
        "status": row["status"],
        "attributes": row["attributes"],
        "started_at": _iso(row["started_at"]),
        "ended_at": _iso(row["ended_at"]),
        "created_at": _iso(row["created_at"]),
    }


@router.get("/api/runs/{run_id}/traces")
def list_run_traces(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    run = db.execute(
        "SELECT id FROM execution_runs WHERE id=? AND tenant_id=?", (run_id, auth["tenant"])
    ).fetchone()
    if not run:
        raise HTTPException(404, "Run not found")
    rows = db.execute(
        "SELECT * FROM traces WHERE tenant_id=? AND execution_id=? ORDER BY created_at",
        (auth["tenant"], run_id),
    ).fetchall()
    return [_trace(row) for row in rows]


@router.get("/api/traces/{trace_id}")
def get_trace(trace_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute(
        "SELECT * FROM traces WHERE tenant_id=? AND trace_id=?", (auth["tenant"], trace_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Trace not found")
    view = _trace(row)
    spans = db.execute(
        "SELECT * FROM spans WHERE tenant_id=? AND trace_id=? ORDER BY started_at, created_at",
        (auth["tenant"], trace_id),
    ).fetchall()
    view["spans"] = [_span(span) for span in spans]
    return view


@router.get("/api/traces/{trace_id}/spans")
def list_trace_spans(trace_id: str, auth=Depends(current_user), db=Depends(get_db)):
    trace = db.execute(
        "SELECT 1 FROM traces WHERE tenant_id=? AND trace_id=?", (auth["tenant"], trace_id)
    ).fetchone()
    if not trace:
        raise HTTPException(404, "Trace not found")
    rows = db.execute(
        "SELECT * FROM spans WHERE tenant_id=? AND trace_id=? ORDER BY started_at, created_at",
        (auth["tenant"], trace_id),
    ).fetchall()
    return [_span(row) for row in rows]

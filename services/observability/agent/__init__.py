"""Agent Team Observability — Trace Context and Span management.

Builds on the existing V057 ``traces``/``spans`` tables and the optional
OpenTelemetry wiring in ``services/observability.py``. This module adds the
Agent-specific trace context that links Parent/Child delegation chains.

Core principle: observability must never change Agent business results. Every
telemetry call is wrapped in try/except and degrades to a no-op on failure.
"""
from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator

logger = logging.getLogger("ipx.observability")


# ─── Trace Context ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AgentTraceContext:
    """Immutable trace context passed through the delegation chain.

    Distinguishes:
    - ``trace_id``: one complete task chain (OTel 32-hex).
    - ``span_id``: one operation within the chain (OTel 16-hex).
    - ``parent_span_id``: call relationship.
    - ``agent_run_id``: business run identifier (NOT the trace_id).
    """

    trace_id: str
    span_id: str
    parent_span_id: str = ""
    tenant_id: str = ""
    agent_run_id: str = ""
    parent_run_id: str = ""
    workflow_id: str = ""
    activity_id: str = ""
    delegation_step_id: str = ""

    def child(self, *, span_id: str | None = None, agent_run_id: str = "", **extra: str) -> "AgentTraceContext":
        """Derive a child context with a new span, same trace."""
        return AgentTraceContext(
            trace_id=self.trace_id,
            span_id=span_id or _new_span_id(),
            parent_span_id=self.span_id,
            tenant_id=self.tenant_id,
            agent_run_id=agent_run_id or self.agent_run_id,
            parent_run_id=self.parent_run_id or self.agent_run_id,
            workflow_id=self.workflow_id,
            activity_id=extra.get("activity_id", self.activity_id),
            delegation_step_id=extra.get("delegation_step_id", self.delegation_step_id),
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "tenant_id": self.tenant_id,
            "agent_run_id": self.agent_run_id,
            "parent_run_id": self.parent_run_id,
            "workflow_id": self.workflow_id,
            "activity_id": self.activity_id,
            "delegation_step_id": self.delegation_step_id,
        }


def _new_trace_id() -> str:
    return uuid.uuid4().hex  # 32 hex chars (OTel format)


def _new_span_id() -> str:
    return uuid.uuid4().hex[:16]  # 16 hex chars (OTel format)


def new_trace_context(
    *,
    tenant_id: str = "",
    agent_run_id: str = "",
    parent_run_id: str = "",
    workflow_id: str = "",
) -> AgentTraceContext:
    """Create a fresh trace context for a root operation."""
    return AgentTraceContext(
        trace_id=_new_trace_id(),
        span_id=_new_span_id(),
        tenant_id=tenant_id,
        agent_run_id=agent_run_id,
        parent_run_id=parent_run_id,
        workflow_id=workflow_id,
    )


# ─── Trace Writer ────────────────────────────────────────────────────────────


def ensure_trace(
    db,
    ctx: AgentTraceContext,
    *,
    execution_id: str = "",
    status: str = "running",
) -> None:
    """Ensure a trace row exists. Never raises.

    Creates a minimal ``execution_runs`` entry if needed to satisfy the FK.
    """
    try:
        db.execute("SAVEPOINT ensure_trace_sp")
        # Ensure execution_runs exists (FK requirement)
        exec_id = execution_id or ctx.agent_run_id or str(uuid.uuid4())
        subject_id = ctx.agent_run_id or str(uuid.uuid4())
        db.execute(
            "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id) VALUES(?,?,?,?,?) "
            "ON CONFLICT (tenant_id, id) DO NOTHING",
            (exec_id, ctx.tenant_id, "agent", "running", subject_id),
        )
        db.execute(
            "INSERT INTO traces(id,tenant_id,execution_id,trace_id,root_span_id,status,started_at) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT (tenant_id, trace_id) DO NOTHING",
            (
                str(uuid.uuid4()), ctx.tenant_id, exec_id,
                ctx.trace_id, ctx.span_id, status,
                datetime.now(timezone.utc),
            ),
        )
        db.execute("RELEASE SAVEPOINT ensure_trace_sp")
    except Exception as error:
        try:
            db.execute("ROLLBACK TO SAVEPOINT ensure_trace_sp")
        except Exception:
            pass
        logger.debug("ensure_trace failed (non-fatal): %s", error, exc_info=True)


# ─── Span Writer ─────────────────────────────────────────────────────────────

#: Span types matching the V057 CHECK constraint.
SPAN_TYPES = frozenset({
    "run", "agent", "model", "tool", "retrieval", "workflow",
    "approval", "artifact", "message", "delegation", "span",
})


def record_span(
    db,
    ctx: AgentTraceContext,
    *,
    span_type: str = "span",
    name: str = "",
    status: str = "running",
    attributes: dict[str, Any] | None = None,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
) -> str | None:
    """Persist a span to the ``spans`` table. Returns the span UUID.

    Never raises — telemetry failure must not break the Agent.
    """
    try:
        # Ensure the parent trace exists (FK requirement)
        ensure_trace(db, ctx)
        span_uuid = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        db.execute(
            "INSERT INTO spans(id,tenant_id,trace_id,span_id,parent_span_id,run_id,"
            "span_type,name,status,attributes,started_at,ended_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?::jsonb,?,?)",
            (
                span_uuid, ctx.tenant_id, ctx.trace_id, ctx.span_id, ctx.parent_span_id,
                ctx.agent_run_id or None, span_type, name[:200], status,
                _json_dumps(attributes or {}), started_at or now, ended_at,
            ),
        )
        return span_uuid
    except Exception as error:
        logger.warning("record_span failed (non-fatal): %s", error, exc_info=True)
        return None


def update_span_status(
    db,
    trace_id: str,
    span_id: str,
    *,
    status: str,
    ended_at: datetime | None = None,
    attributes: dict[str, Any] | None = None,
) -> None:
    """Update a span's terminal status. Never raises."""
    try:
        now = datetime.now(timezone.utc)
        if attributes:
            db.execute(
                "UPDATE spans SET status=?, ended_at=?, attributes=attributes||?::jsonb "
                "WHERE trace_id=? AND span_id=?",
                (status, ended_at or now, _json_dumps(attributes), trace_id, span_id),
            )
        else:
            db.execute(
                "UPDATE spans SET status=?, ended_at=? WHERE trace_id=? AND span_id=?",
                (status, ended_at or now, trace_id, span_id),
            )
    except Exception:
        logger.debug("update_span_status failed (non-fatal)", exc_info=True)


@contextmanager
def span(
    db,
    ctx: AgentTraceContext,
    *,
    span_type: str = "span",
    name: str = "",
    attributes: dict[str, Any] | None = None,
) -> Iterator[AgentTraceContext]:
    """Context manager that records a span with automatic status tracking.

    Usage::

        with span(db, ctx, span_type="delegation", name="create_child") as child_ctx:
            # ... do work ...
            pass  # span recorded as "succeeded" unless exception
    """
    start = datetime.now(timezone.utc)
    child_ctx = ctx.child()
    record_span(
        db, child_ctx, span_type=span_type, name=name,
        status="running", attributes=attributes, started_at=start,
    )
    try:
        yield child_ctx
    except Exception as error:
        update_span_status(
            db, child_ctx.trace_id, child_ctx.span_id,
            status="failed", attributes={"error": str(error)[:500]},
        )
        raise
    else:
        update_span_status(db, child_ctx.trace_id, child_ctx.span_id, status="succeeded")


# ─── Helpers ─────────────────────────────────────────────────────────────────


def _json_dumps(obj: Any) -> str:
    import json
    return json.dumps(obj, ensure_ascii=False, default=str)


__all__ = [
    "AgentTraceContext",
    "new_trace_context",
    "ensure_trace",
    "record_span",
    "update_span_status",
    "span",
    "SPAN_TYPES",
]

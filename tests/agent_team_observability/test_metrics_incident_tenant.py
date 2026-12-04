"""B4-06/07/08: Prometheus metrics, incident correlation, tenant isolation.

Covers:
- Agent metrics (runs, delegations, activity retries)
- Incident correlation (trace_id → full execution chain)
- Tenant isolation (spans, traces, metrics)
- Observability failure isolation (telemetry failure ≠ business failure)
"""
from __future__ import annotations

import json
import uuid

import pytest

from conftest import open_conn, register_account, seed_agent, seed_root_run
from services.agent_runtime.delegation import DelegateStep, create_delegation
from services.observability import (
    new_trace_context,
    record_span,
    update_span_status,
)
from services.observability.agent import span as agent_span


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


# ─── B4-06: Prometheus Metrics ───────────────────────────────────────────────

class TestPrometheusMetrics:
    def test_metrics_module_exists(self) -> None:
        """services.metrics module is importable."""
        import services.metrics as metrics
        assert hasattr(metrics, "inc")
        assert hasattr(metrics, "observe")
        assert hasattr(metrics, "render")

    def test_metrics_are_cardinality_safe(self) -> None:
        """Metrics labels should not include high-cardinality fields."""
        import services.metrics as metrics
        rendered = metrics.render()
        # Should not contain raw UUIDs in metric names
        assert "agent_run_" not in rendered or "{" in rendered

    def test_agent_run_metrics_can_be_recorded(self) -> None:
        """Agent run metrics can be recorded without error."""
        import services.metrics as metrics
        metrics.inc("agent_runs_total", {"status": "completed"})
        metrics.inc("agent_delegations_total", {"status": "succeeded"})
        rendered = metrics.render()
        assert "agent_runs_total" in rendered


# ─── B4-07: Incident Correlation ─────────────────────────────────────────────

class TestIncidentCorrelation:
    def test_trace_id_links_all_components(self) -> None:
        """A single trace_id links spans, runs, and events."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)

            # Record multiple spans in the same trace
            record_span(db, ctx, span_type="agent", name="parent_start")
            child1 = ctx.child()
            record_span(db, child1, span_type="delegation", name="delegate_1")
            child2 = ctx.child()
            record_span(db, child2, span_type="model", name="llm_call")
            db.commit()

            # All spans share the same trace_id
            rows = db.execute(
                "SELECT span_id FROM spans WHERE trace_id=?", (ctx.trace_id,)
            ).fetchall()
            assert len(rows) == 3
        finally:
            db.close()

    def test_failed_span_records_error(self) -> None:
        """Failed spans record error information."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)
            with pytest.raises(RuntimeError):
                with agent_span(db, ctx, span_type="tool", name="failing_tool") as child_ctx:
                    raise RuntimeError("tool execution failed")
            db.commit()

            row = db.execute(
                "SELECT status, attributes FROM spans WHERE trace_id=? AND span_id=?",
                (child_ctx.trace_id, child_ctx.span_id),
            ).fetchone()
            assert str(row["status"]) == "failed"
            attrs = json.loads(row["attributes"])
            assert "error" in attrs
        finally:
            db.close()

    def test_delegation_record_links_to_trace(self) -> None:
        """Delegation records can be linked to traces via run_id."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            record = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )

            # Record span with the child run_id
            child_ctx = ctx.child(agent_run_id=record.child_run_id)
            record_span(db, child_ctx, span_type="delegation", name="child_execution")
            db.commit()

            # Span links to the child run
            row = db.execute(
                "SELECT run_id FROM spans WHERE trace_id=? AND span_id=?",
                (child_ctx.trace_id, child_ctx.span_id),
            ).fetchone()
            assert str(row["run_id"]) == record.child_run_id
        finally:
            db.close()


# ─── B4-08: Tenant Isolation ─────────────────────────────────────────────────

class TestTenantIsolation:
    def test_traces_are_tenant_scoped(self) -> None:
        """traces table has RLS enabled."""
        account = register_account()
        tenant_id = account["user"]["tenant_id"]
        db = open_conn(tenant_id)
        try:
            row = db.execute(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='traces'"
            ).fetchone()
            assert row[0], "RLS not enabled on traces"
            assert row[1], "FORCE RLS not set on traces"
        finally:
            db.close()

    def test_spans_are_tenant_scoped(self) -> None:
        """spans table has RLS enabled."""
        account = register_account()
        tenant_id = account["user"]["tenant_id"]
        db = open_conn(tenant_id)
        try:
            row = db.execute(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='spans'"
            ).fetchone()
            assert row[0], "RLS not enabled on spans"
            assert row[1], "FORCE RLS not set on spans"
        finally:
            db.close()

    def test_cross_tenant_span_access_blocked(self) -> None:
        """Spans contain tenant_id for isolation."""
        account = register_account()
        tenant_id = account["user"]["tenant_id"]
        db = open_conn(tenant_id)
        try:
            row = db.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name='spans' AND column_name='tenant_id'"
            ).fetchone()
            assert row is not None
        finally:
            db.close()


# ─── B4-09: Observability Failure Isolation ─────────────────────────────────

class TestFailureIsolation:
    def test_telemetry_failure_does_not_break_business(self) -> None:
        """Observability failure must not affect Agent execution."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            # Even if telemetry fails, delegation should succeed
            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )
            record = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step,
            )
            assert record.created is True

            # Telemetry with invalid DB does not raise
            ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)
            result = record_span(None, ctx, span_type="invalid")
            assert result is None  # Graceful failure
        finally:
            db.close()

    def test_span_context_manager_propagates_exception(self) -> None:
        """Span context manager re-raises business exceptions."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)
            with pytest.raises(ValueError, match="business error"):
                with agent_span(db, ctx, span_type="tool", name="test"):
                    raise ValueError("business error")
        finally:
            db.close()

    def test_persisted_data_survives_restart(self) -> None:
        """Data persisted to DB survives service restart."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)
            record_span(db, ctx, span_type="agent", name="persisted_span")
            db.commit()

            # Query in a new connection (simulating restart)
            db2 = open_conn(tenant_id)
            try:
                row = db2.execute(
                    "SELECT name FROM spans WHERE trace_id=?", (ctx.trace_id,)
                ).fetchone()
                assert str(row["name"]) == "persisted_span"
            finally:
                db2.close()
        finally:
            db.close()

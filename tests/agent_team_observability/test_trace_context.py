"""B4-01: Trace Context data model tests.

Verifies that AgentTraceContext correctly models the trace/span hierarchy
and that spans are persisted to the existing V057 tables.
"""
from __future__ import annotations

import pytest

from conftest import open_conn, register_account
from services.observability import (
    AgentTraceContext,
    new_trace_context,
    record_span,
    update_span_status,
)
from services.observability.agent import span as agent_span


class TestAgentTraceContext:
    def test_new_trace_context_has_valid_ids(self) -> None:
        ctx = new_trace_context(tenant_id="t1", agent_run_id="r1")
        assert len(ctx.trace_id) == 32  # OTel trace_id
        assert len(ctx.span_id) == 16   # OTel span_id
        assert ctx.tenant_id == "t1"
        assert ctx.agent_run_id == "r1"

    def test_child_derives_same_trace(self) -> None:
        parent = new_trace_context(tenant_id="t1", agent_run_id="r1")
        child = parent.child(agent_run_id="r2")
        assert child.trace_id == parent.trace_id
        assert child.span_id != parent.span_id
        assert child.parent_span_id == parent.span_id
        assert child.agent_run_id == "r2"
        assert child.parent_run_id == "r1"

    def test_grandchild_chain(self) -> None:
        root = new_trace_context(tenant_id="t1", agent_run_id="r1")
        child = root.child(agent_run_id="r2")
        grandchild = child.child(agent_run_id="r3")
        assert grandchild.trace_id == root.trace_id
        assert grandchild.parent_span_id == child.span_id
        assert child.parent_span_id == root.span_id

    def test_to_dict_roundtrip(self) -> None:
        ctx = new_trace_context(tenant_id="t1", agent_run_id="r1", workflow_id="w1")
        d = ctx.to_dict()
        assert d["trace_id"] == ctx.trace_id
        assert d["workflow_id"] == "w1"

    def test_trace_id_is_not_run_id(self) -> None:
        """trace_id and agent_run_id are distinct identifiers."""
        ctx = new_trace_context(tenant_id="t1", agent_run_id="my-run-id")
        assert ctx.trace_id != ctx.agent_run_id


class TestSpanPersistence:
    @pytest.fixture(autouse=True)
    def _db(self):
        import uuid as uuid_mod
        account = register_account()
        self._tenant_id = account["user"]["tenant_id"]
        self._run_id = str(uuid_mod.uuid4())
        self._db = open_conn(self._tenant_id)
        yield
        self._db.close()

    def test_record_span_persists_to_db(self) -> None:
        ctx = new_trace_context(tenant_id=self._tenant_id, agent_run_id=self._run_id)
        span_id = record_span(
            self._db, ctx, span_type="agent", name="test_span", status="running",
        )
        self._db.commit()
        assert span_id is not None

        row = self._db.execute(
            "SELECT * FROM spans WHERE trace_id=? AND span_id=?",
            (ctx.trace_id, ctx.span_id),
        ).fetchone()
        assert row is not None
        assert str(row["span_type"]) == "agent"
        assert str(row["name"]) == "test_span"

    def test_span_context_manager_records_success(self) -> None:
        ctx = new_trace_context(tenant_id=self._tenant_id, agent_run_id=self._run_id)
        with agent_span(self._db, ctx, span_type="delegation", name="test_op") as child_ctx:
            assert child_ctx.trace_id == ctx.trace_id
        self._db.commit()

        row = self._db.execute(
            "SELECT status FROM spans WHERE trace_id=? AND span_id=?",
            (child_ctx.trace_id, child_ctx.span_id),
        ).fetchone()
        assert str(row["status"]) == "succeeded"

    def test_span_context_manager_records_failure(self) -> None:
        ctx = new_trace_context(tenant_id=self._tenant_id, agent_run_id=self._run_id)
        with pytest.raises(RuntimeError):
            with agent_span(self._db, ctx, span_type="delegation", name="failing_op"):
                raise RuntimeError("boom")
        self._db.commit()

        rows = self._db.execute(
            "SELECT status FROM spans WHERE trace_id=?",
            (ctx.trace_id,),
        ).fetchall()
        statuses = [str(r["status"]) for r in rows]
        assert "failed" in statuses

    def test_update_span_status(self) -> None:
        ctx = new_trace_context(tenant_id=self._tenant_id, agent_run_id=self._run_id)
        record_span(self._db, ctx, span_type="model", name="model_call", status="running")
        self._db.commit()

        update_span_status(
            self._db, ctx.trace_id, ctx.span_id,
            status="succeeded", attributes={"tokens": 100},
        )
        self._db.commit()

        row = self._db.execute(
            "SELECT status, attributes FROM spans WHERE trace_id=? AND span_id=?",
            (ctx.trace_id, ctx.span_id),
        ).fetchone()
        assert str(row["status"]) == "succeeded"

    def test_record_span_never_raises(self) -> None:
        """Telemetry failure must not break the Agent."""
        ctx = new_trace_context(tenant_id=self._tenant_id, agent_run_id=self._run_id)
        # Pass invalid db to trigger exception
        result = record_span(None, ctx, span_type="invalid_type")
        assert result is None  # Graceful failure


class TestTenantIsolation:
    def test_spans_are_tenant_scoped(self) -> None:
        """Spans table has RLS enabled."""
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

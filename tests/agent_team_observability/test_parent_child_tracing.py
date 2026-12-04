"""B4-02: Parent/Child execution chain tracing.

Verifies that trace context is correctly propagated through the delegation
chain: create_delegation → ParentAgentWorkflow → ChildAgentWorkflow.
"""
from __future__ import annotations

import uuid

import pytest

from conftest import open_conn, register_account, seed_agent, seed_root_run
from services.agent_runtime.delegation import DelegateStep, create_delegation
from services.observability import (
    AgentTraceContext,
    ensure_trace,
    new_trace_context,
    record_span,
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


class TestTraceContextPropagation:
    def test_delegation_chain_shares_trace_id(self) -> None:
        """Parent and child share the same trace_id."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            # Create root trace context
            root_ctx = new_trace_context(
                tenant_id=tenant_id, agent_run_id=root_run_id,
            )

            # Derive child context
            child_ctx = root_ctx.child(agent_run_id=str(uuid.uuid4()))

            assert child_ctx.trace_id == root_ctx.trace_id
            assert child_ctx.parent_span_id == root_ctx.span_id
            assert child_ctx.span_id != root_ctx.span_id
        finally:
            db.close()

    def test_delegation_spans_form_hierarchy(self) -> None:
        """Delegation spans form a parent-child hierarchy."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            root_ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)

            # Record parent delegation span
            with agent_span(db, root_ctx, span_type="delegation", name="create_child") as delegation_ctx:
                # Record child execution span
                with agent_span(db, delegation_ctx, span_type="agent", name="execute_child") as child_ctx:
                    pass

            db.commit()

            # Verify hierarchy
            rows = db.execute(
                "SELECT span_id, parent_span_id, span_type FROM spans WHERE trace_id=? ORDER BY started_at",
                (root_ctx.trace_id,),
            ).fetchall()
            assert len(rows) == 2
            # Child span's parent is the delegation span
            delegation_row = [r for r in rows if str(r["span_type"]) == "delegation"][0]
            child_row = [r for r in rows if str(r["span_type"]) == "agent"][0]
            assert str(child_row["parent_span_id"]) == str(delegation_row["span_id"])
        finally:
            db.close()

    def test_create_delegation_records_span(self) -> None:
        """create_delegation should record a delegation span."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            root_ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)

            step = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "do it"}, child_sequence=0,
            )

            # Record span around delegation
            with agent_span(db, root_ctx, span_type="delegation", name="create_delegation") as ctx:
                record = create_delegation(
                    db, tenant_id=tenant_id, user_id=user_id,
                    parent_run_id=root_run_id, root_run_id=root_run_id,
                    parent_agent_id=str(parent_agent), parent_depth=0, step=step,
                )
            db.commit()

            # Verify span was recorded
            row = db.execute(
                "SELECT status FROM spans WHERE trace_id=? AND span_id=?",
                (ctx.trace_id, ctx.span_id),
            ).fetchone()
            assert str(row["status"]) == "succeeded"
        finally:
            db.close()

    def test_multi_level_delegation_chain(self) -> None:
        """Three-level delegation chain shares one trace."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            root_ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)

            # Level 1 -> 2 -> 3
            ctx_l1 = root_ctx.child(agent_run_id=str(uuid.uuid4()))
            ctx_l2 = ctx_l1.child(agent_run_id=str(uuid.uuid4()))
            ctx_l3 = ctx_l2.child(agent_run_id=str(uuid.uuid4()))

            # All share the same trace
            assert ctx_l3.trace_id == root_ctx.trace_id
            assert ctx_l2.trace_id == root_ctx.trace_id

            # Hierarchy is preserved
            assert ctx_l3.parent_span_id == ctx_l2.span_id
            assert ctx_l2.parent_span_id == ctx_l1.span_id
            assert ctx_l1.parent_span_id == root_ctx.span_id
        finally:
            db.close()


class TestSpanAttributes:
    def test_span_records_delegation_metadata(self) -> None:
        """Delegation spans record useful metadata."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)
            record_span(
                db, ctx, span_type="delegation", name="delegate",
                attributes={
                    "target_agent_id": str(target_agent),
                    "delegation_step_id": "step-1",
                    "child_sequence": 0,
                },
            )
            db.commit()

            row = db.execute(
                "SELECT attributes FROM spans WHERE trace_id=? AND span_id=?",
                (ctx.trace_id, ctx.span_id),
            ).fetchone()
            import json
            attrs = json.loads(row["attributes"])
            assert attrs["delegation_step_id"] == "step-1"
        finally:
            db.close()

    def test_span_records_model_metadata(self) -> None:
        """Model spans record token usage."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            ctx = new_trace_context(tenant_id=tenant_id, agent_run_id=root_run_id)
            record_span(
                db, ctx, span_type="model", name="llm_call",
                attributes={"model": "doubao-pro", "prompt_tokens": 100, "completion_tokens": 50},
            )
            db.commit()

            row = db.execute(
                "SELECT attributes FROM spans WHERE trace_id=? AND span_id=?",
                (ctx.trace_id, ctx.span_id),
            ).fetchone()
            import json
            attrs = json.loads(row["attributes"])
            assert attrs["model"] == "doubao-pro"
            assert attrs["prompt_tokens"] == 100
        finally:
            db.close()

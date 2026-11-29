from __future__ import annotations

import json

import pytest

from packages.observability_core import (
    AgentTrace,
    Delegation,
    ModelCall,
    RetrievalCall,
    ToolInvocation,
    Tracer,
    faithfulness,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)


def test_trace_aggregates_tokens_cost_and_evidence():
    trace = AgentTrace(run_id="run-1", tenant_id="tenant-1")
    trace.model_calls.extend([
        ModelCall(model="doubao-pro", provider="ark", prompt_tokens=120, completion_tokens=80, cost_usd=0.0012),
        ModelCall(model="doubao-lite", provider="ark", prompt_tokens=30, completion_tokens=20, cost_usd=0.0004),
    ])
    trace.retrievals.append(RetrievalCall(query="框架合同付款条款", evidence_ids=("c1", "c2"), scores=(0.9, 0.4)))
    trace.retrievals.append(RetrievalCall(query="违约条款", evidence_ids=("c2", "c3")))
    trace.tools.append(ToolInvocation(tool="erp.update", call_id="call-1", approved=True, approver="cfo"))
    trace.delegations.append(Delegation(from_agent="supervisor", to_agent="finance-agent", task_id="t1"))

    assert trace.total_tokens == 250
    assert trace.total_cost_usd == pytest.approx(0.0016)
    assert trace.evidence_ids == ["c1", "c2", "c3"]

    payload = json.loads(json.dumps(trace.to_dict()))
    assert payload["totals"]["model_calls"] == 2
    assert payload["tools"][0]["approver"] == "cfo"


def test_retrieval_metrics_match_hand_computed_values():
    retrieved = ["a", "x", "b"]
    relevant = ["a", "b"]
    assert recall_at_k(retrieved, relevant, 2) == 0.5
    assert recall_at_k(retrieved, relevant, 3) == 1.0
    assert precision_at_k(retrieved, relevant, 3) == pytest.approx(2 / 3)
    assert reciprocal_rank(retrieved, relevant) == 1.0
    assert ndcg_at_k(["x", "a"], ["a"], 2) == pytest.approx(1 / __import__("math").log2(3))
    assert ndcg_at_k([], relevant, 3) == 0.0
    assert faithfulness([True, False, True]) == pytest.approx(2 / 3)
    assert faithfulness([]) == 0.0
    with pytest.raises(ValueError, match="k must be"):
        recall_at_k(retrieved, relevant, 0)


def test_tracer_links_nested_spans_under_one_trace():
    tracer = Tracer("ipx-test")
    with tracer.span("agent.run", attributes={"agent_id": "supplier"}) as parent:
        with tracer.span("model.call") as child:
            assert child.parent_id == parent.span_id
            assert child.trace_id == parent.trace_id
        with tracer.span("tool.call") as tool_span:
            assert tool_span.parent_id == parent.span_id

    exported = tracer.export()
    assert [span["name"] for span in exported] == ["agent.run", "model.call", "tool.call"]
    assert exported[0]["parent_id"] is None
    assert all(span["duration_ms"] >= 0 for span in exported)


def test_retrieval_call_rejects_misaligned_scores():
    with pytest.raises(ValueError, match="align"):
        RetrievalCall(query="q", evidence_ids=("a",), scores=(0.5, 0.4))

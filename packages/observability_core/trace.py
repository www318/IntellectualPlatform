"""IPX Eval 的 Agent Trace 与检索指标（文档 §12.1、§12.2）。

OTel 只能看到「一次 HTTP 调用」，看不到「模型为什么这样决策」。Agent Trace
补齐这段：模型调用的 Token 与成本、检索证据、工具执行、Agent 委派、审批结果
都挂在同一个 ``run_id`` 下，才能回答「这次任务的成本与质量是否达标」。

检索指标刻意用纯函数实现，便于在回归测试里对固定数据集做断言。
"""
from __future__ import annotations

import math
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterator, Mapping, Sequence

from ..event_core.envelope import utcnow

#: 与 Prometheus / Grafana 面板对齐的指标名。
METRIC_NAMES = {
    "retrieval_recall": "ipx_retrieval_recall_at_k",
    "retrieval_precision": "ipx_retrieval_precision_at_k",
    "retrieval_mrr": "ipx_retrieval_mrr",
    "retrieval_ndcg": "ipx_retrieval_ndcg_at_k",
    "answer_faithfulness": "ipx_answer_faithfulness",
    "task_success": "ipx_agent_task_success_total",
    "tool_accuracy": "ipx_tool_call_accuracy",
    "token_cost": "ipx_model_token_cost_usd",
    "latency_p95": "ipx_request_latency_p95_seconds",
    "security_violations": "ipx_security_violations_total",
}


def _new_id() -> str:
    return uuid.uuid4().hex[:16]


@dataclass(frozen=True, slots=True)
class ModelCall:
    model: str
    provider: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    request_id: str = ""

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True, slots=True)
class RetrievalCall:
    query: str
    evidence_ids: tuple[str, ...] = ()
    scores: tuple[float, ...] = ()
    strategy: str = "hybrid"

    def __post_init__(self) -> None:
        if self.scores and len(self.scores) != len(self.evidence_ids):
            raise ValueError("scores must align with evidence_ids")


@dataclass(frozen=True, slots=True)
class ToolInvocation:
    tool: str
    call_id: str = ""
    status: str = "succeeded"
    latency_ms: float = 0.0
    approved: bool = False
    approver: str = ""

    def __post_init__(self) -> None:
        if self.status not in {"succeeded", "failed", "denied", "pending"}:
            raise ValueError(f"unsupported tool status: {self.status}")


@dataclass(frozen=True, slots=True)
class Delegation:
    from_agent: str
    to_agent: str
    task_id: str = ""
    accepted: bool = True


@dataclass
class AgentTrace:
    run_id: str
    tenant_id: str = ""
    trace_id: str = field(default_factory=_new_id)
    model_calls: list[ModelCall] = field(default_factory=list)
    retrievals: list[RetrievalCall] = field(default_factory=list)
    tools: list[ToolInvocation] = field(default_factory=list)
    delegations: list[Delegation] = field(default_factory=list)
    approvals: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        return sum(call.total_tokens for call in self.model_calls)

    @property
    def total_cost_usd(self) -> float:
        return round(sum(call.cost_usd for call in self.model_calls), 6)

    @property
    def evidence_ids(self) -> list[str]:
        seen: list[str] = []
        for retrieval in self.retrievals:
            for evidence_id in retrieval.evidence_ids:
                if evidence_id not in seen:
                    seen.append(evidence_id)
        return seen

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "tenant_id": self.tenant_id,
            "trace_id": self.trace_id,
            "totals": {"tokens": self.total_tokens, "cost_usd": self.total_cost_usd,
                       "model_calls": len(self.model_calls), "tool_calls": len(self.tools)},
            "model_calls": [
                {"model": call.model, "provider": call.provider, "prompt_tokens": call.prompt_tokens,
                 "completion_tokens": call.completion_tokens, "cost_usd": call.cost_usd,
                 "latency_ms": call.latency_ms, "request_id": call.request_id}
                for call in self.model_calls
            ],
            "retrievals": [
                {"query": r.query, "evidence_ids": list(r.evidence_ids),
                 "scores": list(r.scores), "strategy": r.strategy}
                for r in self.retrievals
            ],
            "tools": [
                {"tool": tool.tool, "call_id": tool.call_id, "status": tool.status,
                 "latency_ms": tool.latency_ms, "approved": tool.approved, "approver": tool.approver}
                for tool in self.tools
            ],
            "delegations": [
                {"from_agent": item.from_agent, "to_agent": item.to_agent,
                 "task_id": item.task_id, "accepted": item.accepted}
                for item in self.delegations
            ],
            "approvals": list(self.approvals),
        }


@dataclass
class Span:
    name: str
    trace_id: str
    span_id: str = field(default_factory=_new_id)
    parent_id: str | None = None
    started_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    @property
    def duration_ms(self) -> float:
        if self.finished_at is None:
            return 0.0
        return (self.finished_at - self.started_at).total_seconds() * 1000

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_id": self.parent_id,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "duration_ms": round(self.duration_ms, 3),
            "attributes": dict(self.attributes),
        }


class Tracer:
    """最小可用的 span 记录器；导出结构可直接映射到 OTLP。"""

    def __init__(self, service_name: str = "ipx") -> None:
        self.service_name = service_name
        self.spans: list[Span] = []
        self._stack: list[Span] = []

    @contextmanager
    def span(self, name: str, *, trace_id: str | None = None,
             attributes: Mapping[str, Any] | None = None) -> Iterator[Span]:
        parent = self._stack[-1] if self._stack else None
        span = Span(
            name=name,
            trace_id=trace_id or (parent.trace_id if parent else _new_id()),
            parent_id=parent.span_id if parent else None,
            attributes=dict(attributes or {}),
        )
        self.spans.append(span)
        self._stack.append(span)
        try:
            yield span
        finally:
            self._stack.pop()
            span.finished_at = utcnow()

    def export(self) -> list[dict[str, Any]]:
        return [span.to_dict() for span in self.spans]


def recall_at_k(retrieved: Sequence[str], relevant: Sequence[str], k: int) -> float:
    if k < 1:
        raise ValueError("k must be >= 1")
    relevant_set = set(relevant)
    if not relevant_set:
        return 0.0
    hits = len(relevant_set.intersection(retrieved[:k]))
    return hits / len(relevant_set)


def precision_at_k(retrieved: Sequence[str], relevant: Sequence[str], k: int) -> float:
    if k < 1:
        raise ValueError("k must be >= 1")
    top = retrieved[:k]
    if not top:
        return 0.0
    return len(set(top).intersection(relevant)) / len(top)


def reciprocal_rank(retrieved: Sequence[str], relevant: Sequence[str]) -> float:
    relevant_set = set(relevant)
    for rank, item in enumerate(retrieved, start=1):
        if item in relevant_set:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(retrieved: Sequence[str], relevant: Sequence[str], k: int) -> float:
    if k < 1:
        raise ValueError("k must be >= 1")
    relevant_set = set(relevant)
    dcg = sum(1.0 / math.log2(rank + 1)
              for rank, item in enumerate(retrieved[:k], start=1) if item in relevant_set)
    ideal = sum(1.0 / math.log2(rank + 1) for rank in range(1, min(k, len(relevant_set)) + 1))
    return dcg / ideal if ideal else 0.0


def faithfulness(supported: Sequence[bool]) -> float:
    """答案声明中能被检索证据支持的比例。"""
    if not supported:
        return 0.0
    return sum(1 for flag in supported if flag) / len(supported)

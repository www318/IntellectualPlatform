"""IPX Knowledge 混合检索服务（文档 §4.3）。

Dense（Qdrant）、Sparse（Elasticsearch/BM25）和 Graph 三路召回各自只负责
「找候选」，融合、权限复核、版本复核、证据裁剪在服务层统一完成。

两条硬约束：

1. 权限过滤贯穿候选、排序、上下文构建和最终返回——不是只在入口查一次；
2. 只有被激活的文档版本可以进入上下文，否则用户会读到已被替换的旧条款。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

from packages.policy_core import AclEntry, PolicyEngine, Principal, Resource


@dataclass(frozen=True, slots=True)
class Candidate:
    chunk_id: str
    document_id: str
    tenant_id: str
    text: str
    score: float = 0.0
    source_uri: str = ""
    page_from: int | None = None
    page_to: int | None = None
    acl_subjects: frozenset[str] = frozenset()
    acl_public: bool = False
    version: int = 1

    def __post_init__(self) -> None:
        if not self.chunk_id or not self.document_id or not self.tenant_id:
            raise ValueError("candidate requires chunk_id, document_id and tenant_id")
        if self.version < 1:
            raise ValueError("candidate version starts at 1")


@dataclass(frozen=True, slots=True)
class Citation:
    chunk_id: str
    document_id: str
    source_uri: str
    page_from: int | None
    page_to: int | None
    marker: int

    def label(self) -> str:
        if self.page_from is None:
            return f"[{self.marker}] {self.source_uri}"
        if self.page_to and self.page_to != self.page_from:
            return f"[{self.marker}] {self.source_uri} p.{self.page_from}-{self.page_to}"
        return f"[{self.marker}] {self.source_uri} p.{self.page_from}"


@dataclass(frozen=True, slots=True)
class Evidence:
    citation: Citation
    text: str
    score: float
    fusion_score: float


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    evidence: tuple[Evidence, ...]
    citations: tuple[Citation, ...]
    context_text: str
    dropped_unauthorized: int = 0
    dropped_stale_version: int = 0

    @property
    def found(self) -> bool:
        return bool(self.evidence)


def reciprocal_rank_fusion(*rankings: Sequence[Candidate], k: int = 60,
                           weights: Sequence[float] | None = None) -> list[Candidate]:
    """RRF 融合：只依赖名次，不依赖各路分数量纲。"""
    if k < 1:
        raise ValueError("rrf k must be >= 1")
    if weights is not None and len(weights) != len(rankings):
        raise ValueError("weights must match the number of rankings")
    scores: dict[str, float] = {}
    best: dict[str, Candidate] = {}
    for index, ranking in enumerate(rankings):
        weight = 1.0 if weights is None else weights[index]
        for rank, candidate in enumerate(ranking, start=1):
            scores[candidate.chunk_id] = scores.get(candidate.chunk_id, 0.0) + weight / (k + rank)
            current = best.get(candidate.chunk_id)
            if current is None or candidate.score > current.score:
                best[candidate.chunk_id] = candidate
    ordered = sorted(best.values(), key=lambda item: (-scores[item.chunk_id], item.chunk_id))
    return [replace(item, score=round(scores[item.chunk_id], 6)) for item in ordered]


class HybridRetrievalService:
    """融合 + 复核 + 证据构建。索引只作为端口注入，不在这里绑定具体数据库。"""

    def __init__(self, policy: PolicyEngine, *, rrf_k: int = 60, max_evidence: int = 8,
                 max_chars: int = 1600) -> None:
        if max_evidence < 1 or max_chars < 100:
            raise ValueError("max_evidence must be >= 1 and max_chars >= 100")
        self.policy = policy
        self.rrf_k = rrf_k
        self.max_evidence = max_evidence
        self.max_chars = max_chars

    def retrieve(self, *, user: Principal, dense: Sequence[Candidate], sparse: Sequence[Candidate],
                 graph: Sequence[Candidate] = (), active_versions: Mapping[str, int] | None = None,
                 weights: Sequence[float] | None = None) -> RetrievalResult:
        fused = reciprocal_rank_fusion(dense, sparse, graph, k=self.rrf_k,
                                       weights=weights) if graph else reciprocal_rank_fusion(
            dense, sparse, k=self.rrf_k, weights=weights)

        authorized: list[Candidate] = []
        dropped_acl = dropped_version = 0
        for candidate in fused:
            if active_versions is not None and candidate.version != active_versions.get(candidate.document_id):
                dropped_version += 1
                continue
            if not self._may_read(user, candidate):
                dropped_acl += 1
                continue
            authorized.append(candidate)

        chosen = authorized[: self.max_evidence]
        evidence: list[Evidence] = []
        citations: list[Citation] = []
        blocks: list[str] = []
        used = 0
        for index, candidate in enumerate(chosen, start=1):
            remaining = self.max_chars - used
            if remaining <= 0:
                break
            text = candidate.text if len(candidate.text) <= remaining else candidate.text[:remaining].rstrip()
            used += len(text) + 1
            citation = Citation(chunk_id=candidate.chunk_id, document_id=candidate.document_id,
                                source_uri=candidate.source_uri or candidate.document_id,
                                page_from=candidate.page_from, page_to=candidate.page_to, marker=index)
            evidence.append(Evidence(citation=citation, text=text, score=candidate.score,
                                     fusion_score=candidate.score))
            citations.append(citation)
            blocks.append(f"{citation.label()}\n{text}")

        return RetrievalResult(
            evidence=tuple(evidence),
            citations=tuple(citations),
            context_text="\n\n".join(blocks),
            dropped_unauthorized=dropped_acl,
            dropped_stale_version=dropped_version,
        )

    def _may_read(self, user: Principal, candidate: Candidate) -> bool:
        if user.tenant_id != candidate.tenant_id:
            return False
        if candidate.acl_public:
            return True
        resource = Resource(
            id=candidate.document_id,
            tenant_id=candidate.tenant_id,
            kind="document",
            acl=tuple(AclEntry(subject, frozenset({"read"})) for subject in candidate.acl_subjects),
        )
        return self.policy.decide(user=user, resource=resource, action="read").allowed


@dataclass(frozen=True, slots=True)
class ContextBudget:
    """上下文压缩的预算：证据条数与字符数同时受限。"""

    max_evidence: int = 8
    max_chars: int = 1600

    def fits(self, evidence: Sequence[str]) -> bool:
        return len(evidence) <= self.max_evidence and sum(len(item) for item in evidence) <= self.max_chars

    def to_dict(self) -> dict[str, Any]:
        return {"max_evidence": self.max_evidence, "max_chars": self.max_chars}


@dataclass
class RetrievalTrace:
    """检索链路留痕，供 Eval 计算 Recall@K 与排查越权。"""

    dense_count: int = 0
    sparse_count: int = 0
    graph_count: int = 0
    fused_count: int = 0
    returned: int = 0
    dropped_unauthorized: int = 0
    dropped_stale_version: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dense_count": self.dense_count,
            "sparse_count": self.sparse_count,
            "graph_count": self.graph_count,
            "fused_count": self.fused_count,
            "returned": self.returned,
            "dropped_unauthorized": self.dropped_unauthorized,
            "dropped_stale_version": self.dropped_stale_version,
            "extra": dict(self.extra),
        }

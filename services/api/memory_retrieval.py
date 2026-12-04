"""IPX Context Engine Phase 4：记忆与事实的语义召回（混合检索 + RRF）。

记忆检索从词元重叠升级为混合检索：BM25（词法）与向量（hash/真实 embedding）
双路召回后 RRF 融合，常驻 kind 钉选与新鲜度加权沿用 ``rank_memories`` 的策略，
每条命中仍带 ``selection`` 回答"为什么这条进了上下文"。

持久化向量命名空间：Qdrant 集合 ``ipx_memories_<dim>``（可选，默认进程内），
payload 复用 ``VectorStore`` 协议的 ``document_key`` 约定，``memory_id`` 即
document_id——删除记忆时同步删向量点（删除传播的向量侧）。
"""
from __future__ import annotations

import logging
import math
import os
from datetime import UTC, datetime

from services.api.embeddings import get_embedder
from services.api.retrieval import bm25_rank, rrf_fuse
from services.api.vector_store import (
    MemoryVectorStore,
    VectorPoint,
    VectorStore,
    document_key,
)

logger = logging.getLogger("ipx.memory.retrieval")

#: 复用 VectorStore 协议时记忆集合的伪 knowledge_base_id。
MEMORY_NAMESPACE = "__memory__"
#: 常驻 kind：用户画像/反馈/偏好/指令永远有资格进上下文。
STABLE_KINDS = frozenset({"user", "feedback", "preference", "instruction"})
RELEVANCE_FLOOR = 0.16

_STORE: VectorStore | None = None


def memory_retrieval_mode() -> str:
    """hybrid（缺省）/ dense / terms；terms 回退词元重叠旧行为。"""
    return os.getenv("IPX_MEMORY_RETRIEVAL", "hybrid").strip().lower() or "hybrid"


def get_memory_store() -> VectorStore:
    global _STORE
    if _STORE is not None:
        return _STORE
    backend = os.getenv("IPX_VECTOR_BACKEND", "memory").strip().lower() or "memory"
    if backend == "qdrant":
        from services.api.vector_store import QdrantVectorStore

        _STORE = QdrantVectorStore(
            os.getenv("IPX_QDRANT_URL", "http://localhost:6333"),
            os.getenv("IPX_MEMORY_COLLECTION", "ipx_memories"),
        )
    else:
        _STORE = MemoryVectorStore()
    return _STORE


def reset_memory_store() -> None:
    global _STORE
    _STORE = None


def index_memory(tenant_id: str, memory_id: str, content: str, *, kind: str = "") -> None:
    """把一条记忆写进向量命名空间；调用方负责异常兜底。"""
    from services.api.context_access import tenant_of

    tenant_id = tenant_of(tenant_id)
    embedder = get_embedder()
    store = get_memory_store()
    vector = embedder.embed([content])[0]
    store.ensure(len(vector))
    store.upsert(tenant_id, [VectorPoint(
        id=document_key(memory_id, 0),
        vector=vector,
        payload={
            "tenant_id": tenant_id,
            "knowledge_base_id": MEMORY_NAMESPACE,
            "document_id": memory_id,
            "document_key": document_key(memory_id, 0),
            "kind": kind,
        },
    )])


def remove_memory(tenant_id: str, memory_id: str) -> int:
    """删除传播的向量侧：移除该记忆的全部向量点；返回移除条数。"""
    from services.api.context_access import tenant_of

    tenant_id = tenant_of(tenant_id)
    try:
        store = get_memory_store()
        existed = document_key(memory_id, 0) in store.all_point_ids(tenant_id)
        store.delete_document(tenant_id, memory_id)
        return 1 if existed else 0
    except Exception:  # 向量后端不可用不阻断删除主流程
        logger.warning("memory vector cleanup failed memory=%s", memory_id, exc_info=True)
        return 0


def dense_scores(query: str, memories: list[dict], *, embedder=None) -> dict[str, float]:
    """进程内余弦打分（id → score）；批量 embed 一次。"""
    texts = [f"{item.get('kind', '')} {item.get('content', '')}" for item in memories]
    if not texts:
        return {}
    embedder = embedder or get_embedder()
    vectors = embedder.embed([query, *texts])
    query_vector, body_vectors = vectors[0], vectors[1:]
    scores: dict[str, float] = {}
    for item, vector in zip(memories, body_vectors):
        score = _cosine(query_vector, vector)
        if score > 0:
            scores[str(item.get("id") or "")] = score
    return scores


def _cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left)) or 1.0
    right_norm = math.sqrt(sum(b * b for b in right)) or 1.0
    return dot / (left_norm * right_norm)


def hybrid_rank_memories(
    memories: list[dict],
    query: str,
    limit: int = 6,
    *,
    embedder=None,
    dense: dict[str, float] | None = None,
) -> list[dict]:
    """BM25 + 向量双路召回，RRF 融合后加常驻/置信度/新鲜度权重。

    输出仍是记忆 dict（浅拷贝），附 ``selection`` 说明命中理由。
    """
    if not memories:
        return []
    query = (query or "").strip()
    if not query:
        return [dict(item) for item in memories[:limit]]

    rows = []
    for item in memories:
        rows.append({
            "text": f"{item.get('kind', '')} {item.get('content', '')}",
            "filename": str(item.get("kind") or "memory"),
            "chunk_index": 0,
            "document_id": str(item.get("id") or ""),
            "version": 0,
        })
    lexical = bm25_rank(query, rows, limit=len(rows))

    if dense is None:
        try:
            dense = dense_scores(query, memories, embedder=embedder)
        except Exception:
            logger.debug("memory dense scoring failed; lexical only", exc_info=True)
            dense = {}
    dense_ranking = sorted(
        ({"document_id": memory_id, "filename": "dense", "chunk_index": 0, "version": 0,
          "score": score} for memory_id, score in (dense or {}).items()),
        key=lambda hit: -hit["score"],
    )

    rankings = [ranking for ranking in (lexical, dense_ranking) if ranking]
    fused = rrf_fuse(rankings, k=60, weights=[1.0] * len(rankings)) if rankings else []
    fused_by_id = {str(hit["document_id"]): hit for hit in fused}

    query_terms = _terms(query)
    dense = dense or {}
    scored: list[tuple[float, dict]] = []
    for original in memories:
        # 候选池是全部记忆：双路都没命中的项以 0 融合分参与，常驻 kind 才能补位。
        item = dict(original)
        memory_id = str(item.get("id") or "")
        hit = fused_by_id.get(memory_id)
        boost = _context_boost(item)
        combined = (float(hit["score"]) if hit else 0.0) + boost * 0.05
        matched = sorted(query_terms & _terms(f"{item.get('kind', '')} {item.get('content', '')}"))[:6]
        item["selection"] = {
            "score": round(combined, 4),
            "matched": matched,
            "reason": "hybrid" if matched else "pinned_kind",
            "retrieval": (hit or {}).get("retrieval", {}),
        }
        scored.append((combined, item))

    scored.sort(key=lambda pair: -pair[0])
    # 无关查询不注入 project/reference：要么有词元重叠，要么向量相似度过线。
    relevant_ids = {
        str(item.get("id") or "")
        for _, item in scored
        if item["selection"]["matched"] or dense.get(str(item.get("id") or ""), 0.0) >= RELEVANCE_FLOOR
    }
    chosen = [item for _, item in scored if str(item.get("id") or "") in relevant_ids]
    for _, item in scored:
        if len(chosen) >= limit:
            break
        if item.get("kind") in STABLE_KINDS and item not in chosen:
            chosen.append(item)
    return chosen[:limit]


def _context_boost(item: dict) -> float:
    kind = str(item.get("kind") or "")
    durable = 1.2 if kind in STABLE_KINDS else 0.0
    confidence = max(0.0, min(1.0, float(item.get("confidence") or 0.0))) * 0.8
    try:
        created = item.get("created_at")
        age_days = max(0.0, (datetime.now(UTC) - created).total_seconds() / 86400) if isinstance(created, datetime) else 0
    except (TypeError, ValueError):
        age_days = 0
    freshness = 0.5 * max(0.0, 1 - age_days / 365)
    return durable + confidence + freshness


def _terms(value: str) -> set[str]:
    import re

    text = (value or "").casefold()
    terms = set(re.findall(r"[a-z0-9_./:-]{2,}", text))
    for run in re.findall(r"[\u3400-\u9fff]+", text):
        terms.update(run[index : index + 2] for index in range(max(1, len(run) - 1)))
        if len(run) == 1:
            terms.add(run)
    return terms


def select_lines(lines: list[str], question: str, limit: int) -> list[str]:
    """事实/提示行的语义选择：BM25 + 向量双路，RRF 融合后取前 limit 行。"""
    cleaned = [line for line in lines if (line or "").strip()]
    if len(cleaned) <= limit or not (question or "").strip():
        return cleaned[:limit]
    rows = [
        {"text": line, "filename": "fact", "chunk_index": index, "document_id": str(index), "version": 0}
        for index, line in enumerate(cleaned)
    ]
    lexical = bm25_rank(question, rows, limit=len(rows))
    try:
        embedder = get_embedder()
        vectors = embedder.embed([question, *cleaned])
        query_vector, body = vectors[0], vectors[1:]
        dense_ranking = sorted(
            (
                {"document_id": str(index), "filename": "dense", "chunk_index": index,
                 "version": 0, "score": _cosine(query_vector, vector)}
                for index, vector in enumerate(body)
            ),
            key=lambda hit: -hit["score"],
        )
    except Exception:
        dense_ranking = []
    rankings = [ranking for ranking in (lexical, dense_ranking) if ranking]
    if not rankings:
        return cleaned[:limit]
    fused = rrf_fuse(rankings, k=60, weights=[1.0] * len(rankings))
    return [cleaned[int(hit["document_id"])] for hit in fused[:limit]]

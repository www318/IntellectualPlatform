"""知识图谱一跳邻居扩展。

只做一件小事：命中片段所属文档若有共享实体，就把邻居文档中最相关的片段
追加到结果尾部。默认关闭，开关是 ``IPX_GRAPH_RETRIEVAL_ENABLED``；写入侧
（``graph_index``）另有独立开关，两者可以分别启用。
"""
from __future__ import annotations

import logging
import os

from services.api.chunk_store import active_documents, load_chunks
from services.api.retrieval import bm25_rank

logger = logging.getLogger("ipx.graph")


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def enabled() -> bool:
    return _truthy(os.getenv("IPX_GRAPH_RETRIEVAL_ENABLED", "false"))


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def neighbor_document_ids(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    document_ids,
    limit: int = 20,
) -> list[str]:
    """共享实体的一跳邻居文档，按共享强度排序。"""
    ids = [str(item) for item in document_ids if item]
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    rows = db.execute(
        "SELECT de2.document_id AS document_id, SUM(de1.weight * de2.weight) AS score "
        "FROM document_entities de1 "
        "JOIN document_entities de2 ON de2.entity_id = de1.entity_id AND de2.tenant_id = de1.tenant_id "
        "JOIN documents d ON d.id = de2.document_id AND d.tenant_id = de2.tenant_id "
        "WHERE de1.tenant_id = ? AND d.knowledge_base_id = ? AND d.status = 'indexed' "
        f"AND de1.document_id IN ({placeholders}) AND de2.document_id NOT IN ({placeholders}) "
        "GROUP BY de2.document_id ORDER BY score DESC, de2.document_id LIMIT ?",
        (tenant_id, knowledge_base_id, *ids, *ids, limit),
    ).fetchall()
    return [str(row["document_id"]) for row in rows]


def expand_hits(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    question: str,
    hits: list[dict],
    limit: int,
) -> list[dict]:
    """在原结果后追加邻居片段；失败时原样返回，不影响主检索。"""
    if not enabled() or not hits:
        return hits
    try:
        existing = {str(hit.get("document_id", "")) for hit in hits if hit.get("document_id")}
        neighbors = neighbor_document_ids(
            db, tenant_id, knowledge_base_id, existing,
            limit=_int_env("IPX_GRAPH_NEIGHBORS", 20),
        )
        if not neighbors:
            return hits
        wanted = set(neighbors)
        documents = [
            document for document in active_documents(db, tenant_id, knowledge_base_id)
            if str(document["id"]) in wanted
        ]
        if not documents:
            return hits
        chunks = load_chunks(db, tenant_id, knowledge_base_id, documents)
        if not chunks:
            return hits
        cap = _int_env("IPX_GRAPH_EXPANSION_HITS", 2)
        seen = {
            (str(hit.get("document_id", "")), int(hit.get("version") or 0), int(hit.get("chunk_index") or 0))
            for hit in hits
        }
        appended: list[dict] = []
        for hit in bm25_rank(question, chunks, cap * 3):
            key = (str(hit.get("document_id", "")), int(hit.get("version") or 0), int(hit.get("chunk_index") or 0))
            if key in seen:
                continue
            hit["retrieval"] = {"graph": True}
            hit["score_breakdown"] = {**hit.get("score_breakdown", {}), "graph": True}
            appended.append(hit)
            if len(appended) >= cap or len(appended) >= limit:
                break
        return hits + appended
    except Exception as error:
        logger.warning("graph expansion failed; returning base hits: %s", error)
        return hits

"""KG-13 实体解析：候选召回、实体归一与歧义标记。

阶段：Memory Content → Candidate Extraction → Candidate Retrieval
→ Entity Resolution（MERGED 归一 / RETIRED 拒绝）→ Mapping Decision。

语义匹配只产生**待审**候选，绝不自动确认，也绝不把两个企业实体视为同一实体。
"""
from __future__ import annotations

import logging
import math
import os

from services.knowledge_graph.memory_integration import repository
from services.knowledge_graph.memory_integration.models import MappingCandidate

logger = logging.getLogger("ipx.knowledge_graph.memory_mapping")

SEMANTIC_ENV = "IPX_MEMORY_ENTITY_SEMANTIC"
SEMANTIC_ENTITY_LIMIT = 200
SEMANTIC_THRESHOLD = 0.82
NAME_MATCH_SQL = (
    "SELECT e.id AS entity_id,e.name,e.entity_type,e.status,'name' AS basis,"
    "e.name AS matched_value FROM entities e "
    "WHERE e.tenant_id=? AND e.status <> 'RETIRED' AND char_length(e.name) >= 2 "
    "AND position(e.name in ?) > 0 "
    "UNION ALL "
    "SELECT e.id AS entity_id,e.name,e.entity_type,e.status,'alias' AS basis,"
    "a.alias AS matched_value FROM entity_aliases a "
    "JOIN entities e ON e.id=a.entity_id AND e.tenant_id=a.tenant_id "
    "WHERE a.tenant_id=? AND a.status='APPROVED' AND e.status <> 'RETIRED' "
    "AND char_length(a.alias) >= 2 AND position(a.alias in ?) > 0"
)


def semantic_enabled() -> bool:
    return os.getenv(SEMANTIC_ENV, "false").strip().lower() in {"1", "true", "yes", "on"}


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0


def lexical_candidates(db, tenant_id: str, content: str) -> list[dict]:
    """名称与别名精确召回（确定性 SQL，不依赖模型）。"""
    if not content or not content.strip():
        return []
    rows = db.execute(NAME_MATCH_SQL, (tenant_id, content, tenant_id, content)).fetchall()
    return [dict(row) for row in rows]


def semantic_candidates(
    db,
    tenant_id: str,
    content: str,
    *,
    limit: int = 5,
    threshold: float = SEMANTIC_THRESHOLD,
) -> list[dict]:
    """可选语义召回：仅在显式开启且 embedder 可用时执行。"""
    if not semantic_enabled() or not content.strip():
        return []
    rows = db.execute(
        "SELECT id,name,entity_type,status FROM entities WHERE tenant_id=? "
        "AND status='ACTIVE' ORDER BY updated_at DESC, id LIMIT ?",
        (tenant_id, SEMANTIC_ENTITY_LIMIT),
    ).fetchall()
    if not rows:
        return []
    try:
        from services.api.embeddings import get_embedder

        embedder = get_embedder()
        vectors = embedder.embed([content] + [str(row["name"]) for row in rows])
    except Exception:
        logger.warning("semantic entity matching unavailable; skipping", exc_info=True)
        return []
    if not vectors or len(vectors) != len(rows) + 1:
        return []
    query_vector = vectors[0]
    scored: list[dict] = []
    for row, vector in zip(rows, vectors[1:], strict=False):
        similarity = _cosine(query_vector, vector)
        if similarity < threshold:
            continue
        scored.append({
            "entity_id": str(row["id"]),
            "name": row["name"],
            "entity_type": row["entity_type"],
            "status": row["status"],
            "basis": "semantic",
            "matched_value": row["name"],
            "similarity": similarity,
        })
    scored.sort(key=lambda item: -item["similarity"])
    return scored[:limit]


def _resolve_entity(db, tenant_id: str, entity_id: str, status: str) -> tuple[str, str | None, dict | None]:
    """把候选实体归一到规范实体；RETIRED 返回 ``None``。"""
    if status == "MERGED":
        canonical_id, original_id = repository.canonical_entity(db, tenant_id, entity_id)
        row = repository.fetch_entity(db, tenant_id, canonical_id)
        if row is None or row["status"] != "ACTIVE":
            return canonical_id, original_id, None
        return canonical_id, original_id, dict(row)
    row = repository.fetch_entity(db, tenant_id, entity_id)
    if row is None or row["status"] != "ACTIVE":
        return entity_id, None, None
    return entity_id, None, dict(row)


def resolve_candidates(db, tenant_id: str, memory_row, *, limit: int = 10) -> list[MappingCandidate]:
    """返回该 Memory 的实体映射候选；歧义候选只标记，不自动决策。"""
    content = str(memory_row["content"] or "")
    resolved: dict[str, dict] = {}
    for row in lexical_candidates(db, tenant_id, content):
        entity_id, redirected_from, canonical = _resolve_entity(
            db, tenant_id, str(row["entity_id"]), row["status"],
        )
        if canonical is None:
            continue
        basis = row["basis"]
        candidate = {
            "entity_id": entity_id,
            "name": canonical["name"],
            "entity_type": canonical["entity_type"],
            "status": canonical["status"],
            "link_type": "EXACT" if basis == "name" else "ALIAS",
            "match_basis": basis,
            "matched_value": row["matched_value"],
            "confidence": 1.0 if basis == "name" else 0.9,
            "redirected_from": redirected_from,
        }
        existing = resolved.get(entity_id)
        if existing is None or candidate["confidence"] > existing["confidence"]:
            resolved[entity_id] = candidate

    for row in semantic_candidates(db, tenant_id, content):
        entity_id = row["entity_id"]
        if entity_id in resolved:
            continue
        resolved[entity_id] = {
            "entity_id": entity_id,
            "name": row["name"],
            "entity_type": row["entity_type"],
            "status": row["status"],
            "link_type": "SEMANTIC",
            "match_basis": "semantic",
            "matched_value": row["matched_value"],
            "confidence": round(min(0.85, row["similarity"]), 4),
            "redirected_from": None,
        }

    # 同一个命中值对应多个规范实体时标记歧义（同名不同类型/不同实体）。
    by_value: dict[str, set[str]] = {}
    for item in resolved.values():
        by_value.setdefault(str(item["matched_value"]).casefold(), set()).add(item["entity_id"])

    candidates = [
        MappingCandidate(
            entity_id=item["entity_id"],
            name=item["name"],
            entity_type=item["entity_type"],
            status=item["status"],
            link_type=item["link_type"],
            match_basis=item["match_basis"],
            matched_value=item["matched_value"],
            confidence=float(item["confidence"]),
            ambiguous=len(by_value[str(item["matched_value"]).casefold()]) > 1,
            redirected_from=item["redirected_from"],
        )
        for item in resolved.values()
    ]
    candidates.sort(key=lambda item: (
        item.link_type != "EXACT",
        item.link_type != "ALIAS",
        -item.confidence,
        item.name,
        item.entity_id,
    ))
    return candidates[: max(1, limit)]

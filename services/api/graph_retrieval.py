"""KG-10 GraphRAG：受限多跳图扩展、局部社区摘要与证据引用。

在原有「共享实体的一跳邻居文档」之上增加：

* **多跳但有预算**：深度、节点数、边数与命中数都有上限，且每扩展一层都按
  文档 ACL 过滤节点、边与证据；
* **证据引用**：扩展命中来自 ``entity_relation_evidence``，携带关系、证据
  id、来源文档版本、页码与摘录，``generate_answer`` 会把它原样放进 citations；
* **局部社区摘要**：围绕问题实体与已命中文档的实体，生成 2 跳内的实体/关系
  概览，注入提示词的事实段；不构建全局社区索引。

开关沿用 ``IPX_GRAPH_RETRIEVAL_ENABLED``。任何异常都退回原有检索结果，图谱
扩展不能成为回答链路的单点故障。
"""
from __future__ import annotations

import logging
import os
from collections.abc import Iterable

from services.api import graph_acl
from services.api.chunk_store import active_documents, load_chunks
from services.api.document_acl import filter_visible_hits, visible_document_ids
from services.api.entity_acl import visible_entity_ids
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


def _join(values: Iterable[str]) -> str:
    return ",".join(sorted({str(value) for value in values if value}))


def _entity_names(db, tenant_id: str, entity_ids: Iterable[str]) -> dict[str, str]:
    ids = _join(entity_ids)
    if not ids:
        return {}
    rows = db.execute(
        "SELECT id,name FROM entities WHERE tenant_id=? "
        "AND id = ANY(string_to_array(?, ',')::uuid[])",
        (tenant_id, ids),
    ).fetchall()
    return {str(row["id"]): row["name"] for row in rows}


def _seed_entities(
    db, tenant_id: str, document_ids: Iterable[str], limit: int,
) -> list[str]:
    """命中文档涉及的实体：文档提及与事实主语/宾语合并计权。"""
    ids = _join(document_ids)
    if not ids:
        return []
    rows = db.execute(
        "SELECT entity_id,SUM(weight) AS weight FROM ("
        "SELECT de.entity_id,de.weight FROM document_entities de "
        "WHERE de.tenant_id=? AND de.document_id = ANY(string_to_array(?, ',')::uuid[]) "
        "UNION ALL SELECT f.subject_entity_id,1.0 FROM facts f "
        "JOIN fact_evidence fe ON fe.tenant_id=f.tenant_id AND fe.fact_id=f.id "
        "WHERE f.tenant_id=? AND fe.document_id = ANY(string_to_array(?, ',')::uuid[]) "
        "UNION ALL SELECT f.object_entity_id,1.0 FROM facts f "
        "JOIN fact_evidence fe ON fe.tenant_id=f.tenant_id AND fe.fact_id=f.id "
        "WHERE f.tenant_id=? AND f.object_entity_id IS NOT NULL "
        "AND fe.document_id = ANY(string_to_array(?, ',')::uuid[])"
        ") seeds GROUP BY entity_id ORDER BY weight DESC, entity_id LIMIT ?",
        (tenant_id, ids, tenant_id, ids, tenant_id, ids, limit),
    ).fetchall()
    return [str(row["entity_id"]) for row in rows]


def _linked_entities(
    db, tenant_id: str, question: str, limit: int,
) -> list[str]:
    """问题中直接出现的实体名或别名（长度 ≥ 2）。"""
    rows = db.execute(
        "SELECT e.id FROM entities e WHERE e.tenant_id=? AND char_length(e.name) >= 2 "
        "AND (position(e.name in ?) > 0 OR EXISTS ("
        "SELECT 1 FROM entity_aliases a WHERE a.tenant_id=e.tenant_id AND a.entity_id=e.id "
        "AND char_length(a.alias) >= 2 AND position(a.alias in ?) > 0)) "
        "ORDER BY char_length(e.name) DESC, e.name LIMIT ?",
        (tenant_id, question, question, limit),
    ).fetchall()
    return [str(row["id"]) for row in rows]


def _expand_edges(
    db,
    tenant_id: str,
    user_id: str | None,
    seed_ids: list[str],
    *,
    depth: int,
    node_limit: int,
    edge_limit: int,
) -> tuple[set[str], dict[str, int], dict[str, dict]]:
    """逐层扩展关系边；返回可见节点、最短跳数与该层收集到的边。"""
    visited: set[str] = set(seed_ids)
    depths: dict[str, int] = {entity_id: 0 for entity_id in seed_ids}
    frontier: set[str] = set(seed_ids)
    edges: dict[str, dict] = {}
    for level in range(max(1, depth)):
        if not frontier or len(edges) >= edge_limit:
            break
        ids = _join(frontier)
        if not ids:
            break
        rows = db.execute(
            "SELECT id,source_entity_id,target_entity_id,relation,confidence,weight "
            "FROM entity_relations WHERE tenant_id=? AND status='ACTIVE' "
            "AND (source_entity_id = ANY(string_to_array(?, ',')::uuid[]) "
            "OR target_entity_id = ANY(string_to_array(?, ',')::uuid[])) "
            "ORDER BY weight DESC, created_at DESC, id LIMIT ?",
            (tenant_id, ids, ids, min(1000, max((edge_limit - len(edges)) * 3, 50))),
        ).fetchall()
        candidates = [row for row in rows if str(row["id"]) not in edges]
        if not candidates:
            break
        candidate_ids = [str(row["id"]) for row in candidates]
        if user_id:
            visible_edges = graph_acl.filter_visible_edges(
                db, tenant_id, user_id, candidate_ids,
            )
            # filter_visible_edges already verifies both endpoints through
            # visible_entity_ids; deriving nodes from the visible edges avoids
            # repeating the same ACL query on every hop.
            visible_nodes = {
                str(row[key]) for row in candidates
                if str(row["id"]) in visible_edges
                for key in ("source_entity_id", "target_entity_id")
            }
        else:
            visible_edges = set(candidate_ids)
            visible_nodes = {
                str(row[key]) for row in candidates
                for key in ("source_entity_id", "target_entity_id")
            }
        new_frontier: set[str] = set()
        for row in candidates:
            relation_id = str(row["id"])
            if relation_id not in visible_edges:
                continue
            source = str(row["source_entity_id"])
            target = str(row["target_entity_id"])
            if source not in visible_nodes or target not in visible_nodes:
                continue
            additions = [node for node in (source, target) if node not in visited]
            if len(visited) + len(additions) > node_limit:
                continue
            for node in additions:
                visited.add(node)
                depths[node] = level + 1
                new_frontier.add(node)
            if len(edges) >= edge_limit:
                break
            edges[relation_id] = dict(row)
        frontier = new_frontier
        if not frontier:
            break
    return visited, depths, edges


def _evidence_hits(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    user_id: str | None,
    edges: dict[str, dict],
    depths: dict[str, int],
    names: dict[str, str],
    *,
    limit: int,
) -> list[dict]:
    """把关系证据转换为带引用元数据的检索命中。"""
    relation_ids = _join(edges)
    if not relation_ids:
        return []
    rows = db.execute(
        "SELECT e.id,e.relation_id,e.document_id,e.chunk_id,e.excerpt,e.page_start,"
        "e.page_end,e.confidence,d.filename,d.version,left(d.content,1600) AS content "
        "FROM entity_relation_evidence e "
        "JOIN documents d ON d.tenant_id=e.tenant_id AND d.id=e.document_id "
        "WHERE e.tenant_id=? AND e.relation_id = ANY(string_to_array(?, ',')::uuid[]) "
        "AND e.status='ACTIVE' AND d.knowledge_base_id=? AND d.status='indexed' "
        "ORDER BY e.confidence DESC, e.created_at, e.id LIMIT ?",
        (tenant_id, relation_ids, knowledge_base_id, max(limit * 4, 20)),
    ).fetchall()
    if not rows:
        return []
    if user_id:
        try:
            visible_docs = visible_document_ids(
                db, tenant_id, user_id, {str(row["document_id"]) for row in rows},
            )
        except Exception:
            return []
        rows = [row for row in rows if str(row["document_id"]) in visible_docs]
    hits: list[dict] = []
    for row in rows:
        edge = edges.get(str(row["relation_id"]))
        if edge is None:
            continue
        source_id = str(edge["source_entity_id"])
        target_id = str(edge["target_entity_id"])
        hops = max(depths.get(source_id, 0), depths.get(target_id, 0))
        source = names.get(source_id, source_id[:8])
        target = names.get(target_id, target_id[:8])
        text = str(row["excerpt"] or "").strip() or str(row["content"] or "").strip()
        if not text:
            continue
        graph_context = f"{source} --{edge['relation']}--> {target}"
        if hops < 99:
            graph_context += f"（第 {hops} 跳）"
        hits.append({
            "document_id": str(row["document_id"]),
            "filename": row["filename"],
            "version": int(row["version"]),
            "chunk_index": 0,
            "text": text[:1200],
            "start_offset": 0,
            "end_offset": 0,
            "page_start": row["page_start"],
            "page_end": row["page_end"],
            "score": round(float(row["confidence"]) / (1 + min(hops, 3)), 6),
            "score_breakdown": {"graph": True},
            "retrieval": {"graph": True, "hops": hops},
            "graph_context": graph_context,
            "evidence_id": str(row["id"]),
            "graph_evidence": [{
                "relationship_id": str(row["relation_id"]),
                "evidence_id": str(row["id"]),
                "document_id": str(row["document_id"]),
                "document_version": int(row["version"]),
                "excerpt": str(row["excerpt"] or "")[:500],
            }],
        })
        if len(hits) >= limit:
            break
    return hits


def neighbor_document_ids(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    document_ids,
    limit: int = 20,
) -> list[str]:
    """共享实体的一跳邻居文档，按共享强度排序（旧路径，保留兼容）。"""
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


def _legacy_expand_hits(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    question: str,
    hits: list[dict],
    limit: int,
    *,
    user_id: str | None,
) -> list[dict]:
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
    if user_id and appended:
        appended = filter_visible_hits(db, tenant_id, user_id, appended)
    return hits + appended


def expand_hits(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    question: str,
    hits: list[dict],
    limit: int,
    *,
    user_id: str | None = None,
) -> list[dict]:
    """多跳图扩展；异常或无图谱证据时退回原结果。"""
    if not enabled() or not hits:
        return hits
    try:
        existing_docs = {str(hit.get("document_id", "")) for hit in hits if hit.get("document_id")}
        seeds = _seed_entities(
            db, tenant_id, existing_docs, _int_env("IPX_GRAPH_SEED_ENTITIES", 8),
        )
        if user_id and seeds:
            seeds = sorted(visible_entity_ids(db, tenant_id, user_id, seeds))
        if not seeds:
            return _legacy_expand_hits(
                db, tenant_id, knowledge_base_id, question, hits, limit, user_id=user_id,
            )
        visited, depths, edges = _expand_edges(
            db, tenant_id, user_id, seeds,
            depth=min(3, _int_env("IPX_GRAPH_RETRIEVAL_DEPTH", 2)),
            node_limit=_int_env("IPX_GRAPH_MAX_NODES", 50),
            edge_limit=_int_env("IPX_GRAPH_MAX_EDGES", 200),
        )
        if not edges:
            return _legacy_expand_hits(
                db, tenant_id, knowledge_base_id, question, hits, limit, user_id=user_id,
            )
        names = _entity_names(db, tenant_id, visited)
        graph_hits = _evidence_hits(
            db, tenant_id, knowledge_base_id, user_id, edges, depths, names,
            limit=min(limit, _int_env("IPX_GRAPH_RAG_HITS", 3)),
        )
        if not graph_hits:
            return _legacy_expand_hits(
                db, tenant_id, knowledge_base_id, question, hits, limit, user_id=user_id,
            )
        seen = {
            (str(hit.get("document_id", "")), int(hit.get("version") or 0), int(hit.get("chunk_index") or 0))
            for hit in hits
        }
        appended: list[dict] = []
        for hit in graph_hits:
            key = (hit["document_id"], hit["version"], hit["chunk_index"])
            if key in seen:
                continue
            seen.add(key)
            appended.append(hit)
        return hits + appended
    except Exception as error:
        logger.warning("graph expansion failed; returning base hits: %s", error)
        return hits


def community_summary(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    question: str,
    *,
    user_id: str | None = None,
    document_ids: Iterable[str] | None = None,
    entity_limit: int = 8,
) -> dict | None:
    """2 跳内的局部社区摘要；只统计当前用户可见的节点、边与证据。"""
    if not enabled():
        return None
    try:
        seeds = _linked_entities(db, tenant_id, question, entity_limit)
        seeds.extend(_seed_entities(db, tenant_id, document_ids or [], entity_limit))
        seeds = list(dict.fromkeys(seeds))[:entity_limit]
        if user_id and seeds:
            seeds = sorted(visible_entity_ids(db, tenant_id, user_id, seeds))
        if not seeds:
            return None
        visited, _, edges = _expand_edges(
            db, tenant_id, user_id, seeds,
            depth=_int_env("IPX_GRAPH_SUMMARY_DEPTH", 2),
            node_limit=_int_env("IPX_GRAPH_SUMMARY_NODES", 40),
            edge_limit=_int_env("IPX_GRAPH_SUMMARY_EDGES", 80),
        )
        if not edges:
            return None
        names = _entity_names(db, tenant_id, visited)
        entity_rows = db.execute(
            "SELECT entity_type,COUNT(*) AS count FROM entities WHERE tenant_id=? "
            "AND id = ANY(string_to_array(?, ',')::uuid[]) "
            "GROUP BY entity_type ORDER BY count DESC, entity_type",
            (tenant_id, _join(visited)),
        ).fetchall()
        relation_counts: dict[str, int] = {}
        for edge in edges.values():
            relation_counts[str(edge["relation"])] = relation_counts.get(str(edge["relation"]), 0) + 1
        top_limit = _int_env("IPX_GRAPH_SUMMARY_RELATIONS", 8)
        top_edges = sorted(
            edges.values(), key=lambda row: float(row["weight"]), reverse=True,
        )[:top_limit]
        relations = [{
            "source": names.get(str(edge["source_entity_id"]), ""),
            "type": str(edge["relation"]),
            "target": names.get(str(edge["target_entity_id"]), ""),
            "confidence": float(edge["confidence"]),
        } for edge in top_edges]
        evidence_rows = db.execute(
            "SELECT DISTINCT d.id AS document_id,d.filename,d.version FROM entity_relation_evidence e "
            "JOIN documents d ON d.tenant_id=e.tenant_id AND d.id=e.document_id "
            "WHERE e.tenant_id=? AND e.relation_id = ANY(string_to_array(?, ',')::uuid[]) "
            "AND e.status='ACTIVE' AND d.knowledge_base_id=? AND d.status='indexed' "
            "ORDER BY d.filename LIMIT 10",
            (tenant_id, _join(edges), knowledge_base_id),
        ).fetchall()
        if user_id and evidence_rows:
            try:
                visible = visible_document_ids(
                    db, tenant_id, user_id,
                    {str(row["document_id"]) for row in evidence_rows},
                )
            except Exception:
                visible = set()
            evidence_rows = [
                row for row in evidence_rows if str(row["document_id"]) in visible
            ]
        return {
            "entity_count": len(visited),
            "relation_count": len(edges),
            "entity_types": [
                {"type": row["entity_type"], "count": int(row["count"])}
                for row in entity_rows
            ],
            "relation_types": [
                {"type": kind, "count": count}
                for kind, count in sorted(relation_counts.items(), key=lambda item: -item[1])
            ],
            "relations": relations,
            "evidence_sources": [
                {"filename": row["filename"], "version": int(row["version"])}
                for row in evidence_rows
            ],
        }
    except Exception as error:
        logger.warning("graph community summary failed: %s", error)
        return None


def community_summary_text(summary: dict | None) -> str:
    """把社区摘要渲染成一行可注入事实段的中文说明。"""
    if not summary:
        return ""
    parts = [
        "图谱局部社区摘要（最多 2 跳，仅统计可见来源）："
        f"{summary['entity_count']} 个实体、{summary['relation_count']} 条关系。"
    ]
    if summary["entity_types"]:
        parts.append("实体类型：" + "、".join(
            f"{item['type']} {item['count']}" for item in summary["entity_types"][:6]
        ) + "。")
    if summary["relation_types"]:
        parts.append("关系类型：" + "、".join(
            f"{item['type']} {item['count']}" for item in summary["relation_types"][:6]
        ) + "。")
    if summary["relations"]:
        parts.append("主要关系：" + "；".join(
            f"{item['source']} --{item['type']}--> {item['target']}"
            for item in summary["relations"] if item["source"] and item["target"]
        ) + "。")
    if summary["evidence_sources"]:
        parts.append("证据来源：" + "、".join(
            f"{item['filename']}#v{item['version']}" for item in summary["evidence_sources"]
        ) + "。")
    return "".join(parts)

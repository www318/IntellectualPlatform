"""KG-07 图谱查询层。

所有查询都在 SQL 边界内先做**对象级 ACL 预过滤**，再排序与分页；不先把整张
图取出来交给前端隐藏。多跳遍历每扩展一层都调用 :mod:`services.api.graph_acl`
过滤边界，并受深度、节点数、边数、路径数与执行时间预算约束。

这里没有任意 SQL / Cypher 入口：调用方只能组合本模块列出的过滤条件，排序
字段走白名单，标识符先按 UUID 校验。
"""
from __future__ import annotations

import time
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from services.api import graph_acl
from services.api.document_acl import visible_document_ids
from services.api.entity_acl import visible_aliases_by_entity, visible_entity_ids

MAX_SUBGRAPH_DEPTH = 4
MAX_SUBGRAPH_NODES = 300
MAX_SUBGRAPH_EDGES = 600
MAX_PATH_DEPTH = 5
MAX_PATHS = 10
MAX_PARTIAL_PATHS_PER_NODE = 4
DEFAULT_TIMEOUT_MS = 2000

_SORT_COLUMNS = {"name": "e.name", "updated_at": "e.updated_at", "created_at": "e.created_at"}


def _ids(values: Iterable[str] | None) -> str:
    return ",".join(sorted(str(value) for value in values or () if value))


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def _node(row) -> dict:
    return {
        "id": str(row["id"]),
        "type": row["entity_type"],
        "label": row["name"],
        "status": row["status"],
    }


def _edge(row) -> dict:
    return {
        "id": str(row["id"]),
        "source": str(row["source_entity_id"]),
        "target": str(row["target_entity_id"]),
        "type": row["relation"],
        "status": row["status"],
        "confidence": float(row["confidence"]),
        "weight": float(row["weight"]),
        "valid_from": _iso(row["valid_from"]),
        "valid_to": _iso(row["valid_to"]),
    }


def _entity_rows(db, tenant_id: str, entity_ids: Iterable[str]) -> dict[str, Any]:
    ids = _ids(entity_ids)
    if not ids:
        return {}
    rows = db.execute(
        "SELECT id,name,entity_type,status FROM entities "
        "WHERE tenant_id=? AND id = ANY(string_to_array(?, ',')::uuid[])",
        (tenant_id, ids),
    ).fetchall()
    return {str(row["id"]): row for row in rows}


def _incident_edges(
    db,
    tenant_id: str,
    frontier: Iterable[str],
    relation_types: list[str] | None,
    as_of: datetime | None,
    limit: int,
) -> list[Any]:
    ids = _ids(frontier)
    if not ids:
        return []
    sql = (
        "SELECT r.id,r.source_entity_id,r.target_entity_id,r.relation,r.status,"
        "r.confidence,r.weight,r.valid_from,r.valid_to,r.created_at "
        "FROM entity_relations r WHERE r.tenant_id=? AND r.status='ACTIVE' "
        "AND (r.source_entity_id = ANY(string_to_array(?, ',')::uuid[]) "
        "OR r.target_entity_id = ANY(string_to_array(?, ',')::uuid[]))"
    )
    params: list[Any] = [tenant_id, ids, ids]
    if relation_types:
        sql += " AND r.relation = ANY(string_to_array(?, ',')::text[])"
        params.append(",".join(relation_types))
    if as_of is not None:
        sql += (
            " AND (r.valid_from IS NULL OR r.valid_from <= ?)"
            " AND (r.valid_to IS NULL OR r.valid_to >= ?)"
        )
        params.extend([as_of, as_of])
    sql += " ORDER BY r.weight DESC, r.created_at DESC, r.id LIMIT ?"
    params.append(max(1, int(limit)))
    return db.execute(sql, params).fetchall()


def overview(db, tenant_id: str, user_id: str | None, *, admin: bool = False) -> dict:
    """可见图谱规模统计；不可见节点与边不参与任何计数。"""
    visible_entities = visible_entity_ids(db, tenant_id, user_id, None, admin=admin)
    visible_edges = graph_acl.filter_visible_edges(db, tenant_id, user_id, None, admin=admin)

    entity_types: list[dict] = []
    if visible_entities:
        rows = db.execute(
            "SELECT entity_type,COUNT(*) AS count FROM entities WHERE tenant_id=? "
            "AND id = ANY(string_to_array(?, ',')::uuid[]) "
            "GROUP BY entity_type ORDER BY count DESC, entity_type",
            (tenant_id, _ids(visible_entities)),
        ).fetchall()
        entity_types = [{"type": row["entity_type"], "count": int(row["count"])} for row in rows]

    relation_types: list[dict] = []
    if visible_edges:
        rows = db.execute(
            "SELECT relation,COUNT(*) AS count FROM entity_relations WHERE tenant_id=? "
            "AND status='ACTIVE' AND id = ANY(string_to_array(?, ',')::uuid[]) "
            "GROUP BY relation ORDER BY count DESC, relation",
            (tenant_id, _ids(visible_edges)),
        ).fetchall()
        relation_types = [{"type": row["relation"], "count": int(row["count"])} for row in rows]

    evidence_sources = 0
    if visible_edges:
        evidence_sources = len(_visible_evidence_documents(
            db, tenant_id, user_id, visible_edges, admin=admin,
        ))

    builds = {
        row["status"]: int(row["count"])
        for row in db.execute(
            "SELECT status,COUNT(*) AS count FROM kg_build_jobs WHERE tenant_id=? GROUP BY status",
            (tenant_id,),
        ).fetchall()
    }
    ontology = db.execute(
        "SELECT COUNT(*) AS count FROM kg_ontologies WHERE tenant_id=? AND status='ACTIVE'",
        (tenant_id,),
    ).fetchone()
    return {
        "entities": {"total": len(visible_entities), "by_type": entity_types},
        "relationships": {"total": len(visible_edges), "by_type": relation_types},
        "documents": {"evidence_sources": evidence_sources},
        "builds": builds,
        "ontologies": {"active": int(ontology["count"]) if ontology else 0},
        "limits": {
            "max_depth": MAX_SUBGRAPH_DEPTH,
            "max_nodes": MAX_SUBGRAPH_NODES,
            "max_edges": MAX_SUBGRAPH_EDGES,
            "max_paths": MAX_PATHS,
        },
    }


def _visible_evidence_documents(
    db, tenant_id: str, user_id: str | None, relation_ids: Iterable[str], *, admin: bool,
) -> set[str]:
    ids = _ids(relation_ids)
    if not ids:
        return set()
    rows = db.execute(
        "SELECT DISTINCT document_id FROM entity_relation_evidence "
        "WHERE tenant_id=? AND relation_id = ANY(string_to_array(?, ',')::uuid[])",
        (tenant_id, ids),
    ).fetchall()
    documents = {str(row["document_id"]) for row in rows}
    if admin or not documents:
        return documents
    try:
        return visible_document_ids(db, tenant_id, user_id, documents)
    except Exception:
        return set()


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def list_entities(
    db,
    tenant_id: str,
    user_id: str | None,
    *,
    admin: bool = False,
    query: str | None = None,
    entity_types: list[str] | None = None,
    status: str = "ACTIVE",
    source_document_id: str | None = None,
    knowledge_base_id: str | None = None,
    updated_from: datetime | None = None,
    updated_to: datetime | None = None,
    sort: str = "name",
    order: str = "asc",
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """实体搜索：ACL 过滤后再应用类型/来源/时间过滤、排序与分页。"""
    visible = visible_entity_ids(db, tenant_id, user_id, None, admin=admin)
    if not visible:
        return {"items": [], "total": 0, "limit": limit, "offset": offset}

    where = ["e.tenant_id=?", "e.id = ANY(string_to_array(?, ',')::uuid[])"]
    params: list[Any] = [tenant_id, _ids(visible)]
    if status and status != "ALL":
        where.append("e.status=?")
        params.append(status)
    if entity_types:
        where.append("e.entity_type = ANY(string_to_array(?, ',')::text[])")
        params.append(",".join(entity_types))
    if query:
        where.append("(e.name ILIKE ? ESCAPE '\\' OR EXISTS ("
                     "SELECT 1 FROM entity_aliases a WHERE a.tenant_id=e.tenant_id "
                     "AND a.entity_id=e.id AND a.alias ILIKE ? ESCAPE '\\'))")
        pattern = _like(query)
        params.extend([pattern, pattern])
    if source_document_id:
        where.append(
            "(EXISTS (SELECT 1 FROM document_entities de WHERE de.tenant_id=e.tenant_id "
            "AND de.entity_id=e.id AND de.document_id=?) OR EXISTS ("
            "SELECT 1 FROM facts f JOIN fact_evidence fe "
            "ON fe.tenant_id=f.tenant_id AND fe.fact_id=f.id "
            "WHERE f.tenant_id=e.tenant_id AND fe.document_id=? "
            "AND (f.subject_entity_id=e.id OR f.object_entity_id=e.id)))"
        )
        params.extend([source_document_id, source_document_id])
    if knowledge_base_id:
        where.append(
            "(EXISTS (SELECT 1 FROM document_entities de "
            "JOIN documents d ON d.tenant_id=de.tenant_id AND d.id=de.document_id "
            "WHERE de.tenant_id=e.tenant_id AND de.entity_id=e.id "
            "AND d.knowledge_base_id=?) OR EXISTS ("
            "SELECT 1 FROM facts f JOIN fact_evidence fe "
            "ON fe.tenant_id=f.tenant_id AND fe.fact_id=f.id "
            "JOIN documents d ON d.tenant_id=fe.tenant_id AND d.id=fe.document_id "
            "WHERE f.tenant_id=e.tenant_id AND d.knowledge_base_id=? "
            "AND (f.subject_entity_id=e.id OR f.object_entity_id=e.id)))"
        )
        params.extend([knowledge_base_id, knowledge_base_id])
    if updated_from is not None:
        where.append("e.updated_at >= ?")
        params.append(updated_from)
    if updated_to is not None:
        where.append("e.updated_at <= ?")
        params.append(updated_to)

    predicate = " AND ".join(where)
    total = int(db.execute(
        f"SELECT COUNT(*) AS count FROM entities e WHERE {predicate}", tuple(params),
    ).fetchone()["count"])

    column = _SORT_COLUMNS.get(sort, "e.name")
    direction = "DESC" if str(order).lower() == "desc" else "ASC"
    rows = db.execute(
        "SELECT e.id,e.name,e.entity_type,e.description,e.status,e.properties,e.version,"
        "e.ontology_version,e.created_at,e.updated_at FROM entities e "
        f"WHERE {predicate} ORDER BY {column} {direction}, e.id LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()
    aliases = visible_aliases_by_entity(
        db, tenant_id, user_id, [str(row["id"]) for row in rows], admin=admin,
    )
    items = [
        {
            "id": str(row["id"]),
            "name": row["name"],
            "entity_type": row["entity_type"],
            "description": row["description"],
            "status": row["status"],
            "properties": row["properties"] or {},
            "version": int(row["version"]),
            "ontology_version": int(row["ontology_version"]),
            "aliases": aliases.get(str(row["id"]), []),
            "created_at": _iso(row["created_at"]),
            "updated_at": _iso(row["updated_at"]),
        }
        for row in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def get_entity(
    db, tenant_id: str, user_id: str | None, entity_id: str, *, admin: bool = False,
) -> dict | None:
    """实体详情；不存在与不可见都返回 ``None``，不泄露存在性。"""
    row = db.execute(
        "SELECT id,name,entity_type,description,properties,status,version,ontology_version,"
        "merged_into_id,created_at,updated_at FROM entities WHERE tenant_id=? AND id=?",
        (tenant_id, entity_id),
    ).fetchone()
    if row is None:
        return None
    permissions = graph_acl.get_effective_permissions(
        db, tenant_id, user_id, entity_id, admin=admin,
    )
    if not permissions.get("can_read"):
        return None
    incident = db.execute(
        "SELECT id FROM entity_relations WHERE tenant_id=? AND status='ACTIVE' "
        "AND (source_entity_id=? OR target_entity_id=?)",
        (tenant_id, entity_id, entity_id),
    ).fetchall()
    visible_edges = graph_acl.filter_visible_edges(
        db, tenant_id, user_id, [str(item["id"]) for item in incident], admin=admin,
    )
    sources = permissions.get("visible_sources", [])
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "entity_type": row["entity_type"],
        "description": row["description"],
        "properties": row["properties"] or {},
        "status": row["status"],
        "version": int(row["version"]),
        "ontology_version": int(row["ontology_version"]),
        "merged_into_id": str(row["merged_into_id"]) if row["merged_into_id"] else None,
        "aliases": permissions.get("visible_aliases", []),
        "sources": sources,
        "source_count": len(sources),
        "relationship_count": len(visible_edges),
        "created_at": _iso(row["created_at"]),
        "updated_at": _iso(row["updated_at"]),
    }


def neighbors(
    db,
    tenant_id: str,
    user_id: str | None,
    entity_id: str,
    *,
    admin: bool = False,
    direction: str = "both",
    relation_types: list[str] | None = None,
    as_of: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict | None:
    """一跳邻居；按 ACL 过滤后再分页，不返回隐藏节点与边。"""
    if not graph_acl.can_read_entity(db, tenant_id, user_id, entity_id, admin=admin):
        return None
    clause = {
        "out": "r.source_entity_id=?",
        "in": "r.target_entity_id=?",
    }.get(direction, "(r.source_entity_id=? OR r.target_entity_id=?)")
    params: list[Any] = [tenant_id]
    params.extend([entity_id] * (2 if "OR" in clause else 1))
    sql = (
        "SELECT r.id,r.source_entity_id,r.target_entity_id,r.relation,r.status,"
        "r.confidence,r.weight,r.valid_from,r.valid_to,r.created_at "
        f"FROM entity_relations r WHERE r.tenant_id=? AND r.status='ACTIVE' AND {clause}"
    )
    if relation_types:
        sql += " AND r.relation = ANY(string_to_array(?, ',')::text[])"
        params.append(",".join(relation_types))
    if as_of is not None:
        sql += (
            " AND (r.valid_from IS NULL OR r.valid_from <= ?)"
            " AND (r.valid_to IS NULL OR r.valid_to >= ?)"
        )
        params.extend([as_of, as_of])
    scan_cap = min(1000, max(200, (limit + offset) * 4))
    sql += " ORDER BY r.weight DESC, r.created_at DESC, r.id LIMIT ?"
    params.append(scan_cap)
    candidates = db.execute(sql, params).fetchall()
    visible = graph_acl.filter_visible_edges(
        db, tenant_id, user_id, [str(row["id"]) for row in candidates], admin=admin,
    )
    filtered = [row for row in candidates if str(row["id"]) in visible]
    page = filtered[offset: offset + limit]
    endpoints = {
        str(row[key]) for row in page
        for key in ("source_entity_id", "target_entity_id")
    }
    rows = _entity_rows(db, tenant_id, endpoints)
    items = []
    for row in page:
        source, target = str(row["source_entity_id"]), str(row["target_entity_id"])
        other = target if source == entity_id else source
        if other not in rows:  # fail-closed：端点不可见则不返回这条边
            continue
        items.append({
            "direction": "out" if source == entity_id else "in",
            "relationship": _edge(row),
            "node": _node(rows[other]),
        })
    return {
        "items": items,
        "total": len(filtered),
        "limit": limit,
        "offset": offset,
        "truncated": len(candidates) >= scan_cap,
    }


def list_relationships(
    db,
    tenant_id: str,
    user_id: str | None,
    *,
    admin: bool = False,
    entity_id: str | None = None,
    relation_types: list[str] | None = None,
    status: str = "ACTIVE",
    as_of: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """关系检索；先按 ACL 过滤再分页，Agent 与 HTTP 共用同一实现。"""
    where = ["r.tenant_id=?"]
    params: list[Any] = [tenant_id]
    if entity_id:
        where.append("(r.source_entity_id=? OR r.target_entity_id=?)")
        params.extend([entity_id, entity_id])
    if status and status != "ALL":
        where.append("r.status=?")
        params.append(status)
    if relation_types:
        where.append("r.relation = ANY(string_to_array(?, ',')::text[])")
        params.append(",".join(relation_types))
    if as_of is not None:
        where.append(
            "(r.valid_from IS NULL OR r.valid_from <= ?) "
            "AND (r.valid_to IS NULL OR r.valid_to >= ?)"
        )
        params.extend([as_of, as_of])
    scan_cap = min(1000, max(200, (limit + offset) * 4))
    rows = db.execute(
        "SELECT r.id,r.source_entity_id,r.target_entity_id,r.relation,r.status,"
        "r.confidence,r.weight,r.valid_from,r.valid_to,r.created_at "
        f"FROM entity_relations r WHERE {' AND '.join(where)} "
        "ORDER BY r.weight DESC, r.created_at DESC, r.id LIMIT ?",
        (*params, scan_cap),
    ).fetchall()
    visible = graph_acl.filter_visible_edges(
        db, tenant_id, user_id, [str(row["id"]) for row in rows], admin=admin,
    )
    filtered = [row for row in rows if str(row["id"]) in visible]
    page = filtered[offset: offset + limit]
    endpoints = {
        str(row[key]) for row in page
        for key in ("source_entity_id", "target_entity_id")
    }
    nodes = _entity_rows(db, tenant_id, endpoints)
    evidence_counts: dict[str, int] = {}
    if page:
        counts = db.execute(
            "SELECT relation_id,COUNT(*) AS count FROM entity_relation_evidence "
            "WHERE tenant_id=? AND status='ACTIVE' "
            "AND relation_id = ANY(string_to_array(?, ',')::uuid[]) GROUP BY relation_id",
            (tenant_id, _ids(str(row["id"]) for row in page)),
        ).fetchall()
        evidence_counts = {str(row["relation_id"]): int(row["count"]) for row in counts}
    items = []
    for row in page:
        source = str(row["source_entity_id"])
        target = str(row["target_entity_id"])
        if source not in nodes or target not in nodes:  # fail-closed
            continue
        items.append({
            "relationship": _edge(row),
            "source": _node(nodes[source]),
            "target": _node(nodes[target]),
            "evidence_count": evidence_counts.get(str(row["id"]), 0),
        })
    return {
        "items": items,
        "total": len(filtered),
        "limit": limit,
        "offset": offset,
        "truncated": len(rows) >= scan_cap,
    }


def get_relationship(
    db, tenant_id: str, user_id: str | None, relationship_id: str, *, admin: bool = False,
) -> dict | None:
    row = db.execute(
        "SELECT r.id,r.source_entity_id,r.target_entity_id,r.relation,r.status,"
        "r.confidence,r.weight,r.properties,r.ontology_version,r.version,"
        "r.valid_from,r.valid_to,r.tx_from,r.tx_to,r.created_at "
        "FROM entity_relations r WHERE r.tenant_id=? AND r.id=?",
        (tenant_id, relationship_id),
    ).fetchone()
    if row is None:
        return None
    if not graph_acl.can_read_relationship(
        db, tenant_id, user_id, relationship_id, admin=admin,
    ):
        return None
    endpoints = _entity_rows(
        db, tenant_id,
        [str(row["source_entity_id"]), str(row["target_entity_id"])],
    )
    if str(row["source_entity_id"]) not in endpoints:
        return None
    evidence_rows = db.execute(
        "SELECT id,relation_id,document_id,source_type,chunk_id,excerpt,page_start,page_end,"
        "confidence,status,created_at FROM entity_relation_evidence WHERE tenant_id=? "
        "AND relation_id=? AND status='ACTIVE' ORDER BY created_at",
        (tenant_id, relationship_id),
    ).fetchall()
    evidence = graph_acl.visible_evidence(
        db, tenant_id, user_id, evidence_rows, admin=admin,
    )
    documents = _document_rows(
        db, tenant_id, {str(item["document_id"]) for item in evidence},
    )
    return {
        "id": str(row["id"]),
        "type": row["relation"],
        "status": row["status"],
        "confidence": float(row["confidence"]),
        "weight": float(row["weight"]),
        "properties": row["properties"] or {},
        "ontology_version": int(row["ontology_version"]),
        "version": int(row["version"]),
        "valid_from": _iso(row["valid_from"]),
        "valid_to": _iso(row["valid_to"]),
        "tx_from": _iso(row["tx_from"]),
        "tx_to": _iso(row["tx_to"]),
        "source": _node(endpoints[str(row["source_entity_id"])]),
        "target": _node(endpoints[str(row["target_entity_id"])]),
        "evidence": [
            _evidence_dict(item, documents.get(str(item["document_id"])))
            for item in evidence
        ],
        "created_at": _iso(row["created_at"]),
    }


def subgraph(
    db,
    tenant_id: str,
    user_id: str | None,
    center: str,
    *,
    admin: bool = False,
    depth: int = 2,
    node_limit: int = 100,
    edge_limit: int = 200,
    entity_types: list[str] | None = None,
    relation_types: list[str] | None = None,
    as_of: datetime | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> dict | None:
    """以 ``center`` 为起点的受限子图；每层边界都重新执行 ACL。"""
    if not graph_acl.can_read_entity(db, tenant_id, user_id, center, admin=admin):
        return None
    depth = max(1, min(int(depth), MAX_SUBGRAPH_DEPTH))
    node_limit = max(1, min(int(node_limit), MAX_SUBGRAPH_NODES))
    edge_limit = max(1, min(int(edge_limit), MAX_SUBGRAPH_EDGES))
    deadline = time.monotonic() + max(0.05, min(int(timeout_ms), 5000) / 1000)

    center_row = _entity_rows(db, tenant_id, [center]).get(center)
    if center_row is None:
        return None
    nodes: dict[str, dict] = {center: _node(center_row)}
    edges: dict[str, dict] = {}
    frontier: set[str] = {center}
    truncated = timed_out = False
    explored = 0

    for _ in range(depth):
        if not frontier:
            break
        if time.monotonic() > deadline:
            timed_out = truncated = True
            break
        if len(nodes) >= node_limit or len(edges) >= edge_limit:
            truncated = True
            break
        explored += 1
        remaining = edge_limit - len(edges)
        candidates = _incident_edges(
            db, tenant_id, frontier, relation_types, as_of,
            limit=min(1000, max(remaining * 3, 50)),
        )
        visible = graph_acl.filter_visible_edges(
            db, tenant_id, user_id, [str(row["id"]) for row in candidates], admin=admin,
        )
        if not visible:
            break
        endpoints = {
            str(row[key]) for row in candidates if str(row["id"]) in visible
            for key in ("source_entity_id", "target_entity_id")
        }
        rows = _entity_rows(db, tenant_id, endpoints)
        new_frontier: set[str] = set()
        for row in candidates:
            relation_id = str(row["id"])
            if relation_id not in visible or relation_id in edges:
                continue
            source, target = str(row["source_entity_id"]), str(row["target_entity_id"])
            additions = [node for node in (source, target) if node not in nodes]
            # 类型过滤同时限制遍历，避免只显示半条链路造成误读。
            if any(
                node not in rows
                or (entity_types and rows[node]["entity_type"] not in entity_types)
                for node in additions
            ):
                continue
            if len(nodes) + len(additions) > node_limit or len(edges) >= edge_limit:
                truncated = True
                break
            for node in additions:
                nodes[node] = _node(rows[node])
                new_frontier.add(node)
            edges[relation_id] = _edge(row)
        frontier = new_frontier
        if time.monotonic() > deadline:
            timed_out = truncated = True
            break

    return {
        "center": center,
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "truncated": truncated,
        "timed_out": timed_out,
        "visited_depth": explored,
        "limits": {"depth": depth, "nodes": node_limit, "edges": edge_limit},
    }


def paths(
    db,
    tenant_id: str,
    user_id: str | None,
    source_id: str,
    target_id: str,
    *,
    admin: bool = False,
    max_depth: int = 4,
    max_paths: int = 5,
    relation_types: list[str] | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> dict | None:
    """受限多跳路径：逐层 ACL、去环、路径数与时间预算。"""
    if not graph_acl.can_read_entity(db, tenant_id, user_id, source_id, admin=admin):
        return None
    if not graph_acl.can_read_entity(db, tenant_id, user_id, target_id, admin=admin):
        return None
    max_depth = max(1, min(int(max_depth), MAX_PATH_DEPTH))
    max_paths = max(1, min(int(max_paths), MAX_PATHS))
    deadline = time.monotonic() + max(0.05, min(int(timeout_ms), 5000) / 1000)

    found: list[dict] = []
    partials: dict[str, list[tuple[list[str], list[dict]]]] = {source_id: [([source_id], [])]}
    truncated = timed_out = False

    for _ in range(max_depth):
        if not partials or len(found) >= max_paths:
            break
        if time.monotonic() > deadline:
            timed_out = truncated = True
            break
        candidates = _incident_edges(
            db, tenant_id, partials.keys(), relation_types, None,
            limit=min(2000, max(200, 100 * len(partials))),
        )
        visible = graph_acl.filter_visible_edges(
            db, tenant_id, user_id, [str(row["id"]) for row in candidates], admin=admin,
        )
        incident: dict[str, list[dict]] = {}
        for row in candidates:
            relation_id = str(row["id"])
            if relation_id not in visible:
                continue
            for key in ("source_entity_id", "target_entity_id"):
                incident.setdefault(str(row[key]), []).append(_edge(row))
        next_partials: dict[str, list[tuple[list[str], list[dict]]]] = {}
        for node, partial_list in partials.items():
            for path_nodes, path_edges in partial_list:
                for edge in incident.get(node, []):
                    nxt = edge["target"] if edge["source"] == node else edge["source"]
                    if nxt in path_nodes:  # 去环
                        continue
                    new_nodes = path_nodes + [nxt]
                    new_edges = path_edges + [edge]
                    if nxt == target_id:
                        found.append({"nodes": new_nodes, "edges": new_edges})
                        if len(found) >= max_paths:
                            truncated = True
                            break
                    else:
                        bucket = next_partials.setdefault(nxt, [])
                        if len(bucket) < MAX_PARTIAL_PATHS_PER_NODE:
                            bucket.append((new_nodes, new_edges))
                if len(found) >= max_paths:
                    break
            if len(found) >= max_paths:
                break
        partials = next_partials
        if time.monotonic() > deadline:
            timed_out = truncated = True
            break

    needed = {node for path in found for node in path["nodes"]}
    rows = _entity_rows(db, tenant_id, needed)
    results = []
    for path in found:
        if any(node not in rows for node in path["nodes"]):  # fail-closed
            continue
        results.append({
            "nodes": [_node(rows[node]) for node in path["nodes"]],
            "edges": path["edges"],
            "length": len(path["edges"]),
        })
    return {
        "source": source_id,
        "target": target_id,
        "paths": results,
        "truncated": truncated,
        "timed_out": timed_out,
        "limits": {"max_depth": max_depth, "max_paths": max_paths},
    }


def _document_rows(db, tenant_id: str, document_ids: Iterable[str]) -> dict[str, dict]:
    ids = _ids(document_ids)
    if not ids:
        return {}
    rows = db.execute(
        "SELECT id,filename,version FROM documents "
        "WHERE tenant_id=? AND id = ANY(string_to_array(?, ',')::uuid[])",
        (tenant_id, ids),
    ).fetchall()
    return {
        str(row["id"]): {
            "id": str(row["id"]),
            "filename": row["filename"],
            "version": int(row["version"]),
        }
        for row in rows
    }


def _evidence_dict(row, document: dict | None = None) -> dict:
    item = dict(row)
    return {
        "id": str(item["id"]),
        "relation_id": str(item["relation_id"]),
        "document_id": str(item["document_id"]),
        "source_type": item.get("source_type", ""),
        "chunk_id": str(item["chunk_id"]) if item.get("chunk_id") else None,
        "excerpt": item.get("excerpt", ""),
        "page_start": item.get("page_start"),
        "page_end": item.get("page_end"),
        "confidence": float(item.get("confidence") or 0),
        "status": item.get("status", ""),
        "document": document,
        "created_at": _iso(item.get("created_at")),
    }


def get_evidence(
    db, tenant_id: str, user_id: str | None, evidence_id: str, *, admin: bool = False,
) -> dict | None:
    row = db.execute(
        "SELECT e.id,e.relation_id,e.document_id,e.source_type,e.source_id,e.source_version,"
        "e.chunk_id,e.extraction_run_id,e.excerpt,e.page_start,e.page_end,e.confidence,"
        "e.status,e.created_at,d.filename,d.version AS document_version "
        "FROM entity_relation_evidence e "
        "JOIN documents d ON d.tenant_id=e.tenant_id AND d.id=e.document_id "
        "WHERE e.tenant_id=? AND e.id=?",
        (tenant_id, evidence_id),
    ).fetchone()
    if row is None:
        return None
    visible = graph_acl.visible_evidence(
        db, tenant_id, user_id,
        [{"document_id": str(row["document_id"])}], admin=admin,
    )
    if not visible:
        return None
    return {
        "id": str(row["id"]),
        "relation_id": str(row["relation_id"]),
        "source_type": row["source_type"],
        "source_version": row["source_version"],
        "chunk_id": str(row["chunk_id"]) if row["chunk_id"] else None,
        "extraction_run_id": str(row["extraction_run_id"]) if row["extraction_run_id"] else None,
        "excerpt": row["excerpt"],
        "page_start": row["page_start"],
        "page_end": row["page_end"],
        "confidence": float(row["confidence"]),
        "status": row["status"],
        "document": {
            "id": str(row["document_id"]),
            "filename": row["filename"],
            "version": int(row["document_version"]),
        },
        "created_at": _iso(row["created_at"]),
    }


def list_builds(
    db,
    tenant_id: str,
    *,
    status: str | None = None,
    document_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    where = ["tenant_id=?"]
    params: list[Any] = [tenant_id]
    if status and status != "ALL":
        where.append("status=?")
        params.append(status)
    if document_id:
        where.append("document_id=?")
        params.append(document_id)
    predicate = " AND ".join(where)
    total = int(db.execute(
        f"SELECT COUNT(*) AS count FROM kg_build_jobs WHERE {predicate}", tuple(params),
    ).fetchone()["count"])
    rows = db.execute(
        "SELECT id,document_id,document_version,ontology_version,status,processed_count,"
        "error_count,last_error,created_at,started_at,completed_at FROM kg_build_jobs "
        f"WHERE {predicate} ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()
    return {
        "items": [_build_dict(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def _build_dict(row) -> dict:
    return {
        "id": str(row["id"]),
        "document_id": str(row["document_id"]),
        "document_version": row["document_version"],
        "ontology_version": int(row["ontology_version"]),
        "status": row["status"],
        "processed_count": int(row["processed_count"]),
        "error_count": int(row["error_count"]),
        "last_error": row["last_error"],
        "created_at": _iso(row["created_at"]),
        "started_at": _iso(row["started_at"]),
        "completed_at": _iso(row["completed_at"]),
    }


def get_build(db, tenant_id: str, build_id: str) -> dict | None:
    row = db.execute(
        "SELECT id,document_id,document_version,ontology_version,status,processed_count,"
        "error_count,last_error,created_at,started_at,completed_at FROM kg_build_jobs "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, build_id),
    ).fetchone()
    return _build_dict(row) if row else None


def list_audit(
    db,
    tenant_id: str,
    *,
    action: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    where = ["tenant_id=?"]
    params: list[Any] = [tenant_id]
    if action:
        where.append("action = ?")
        params.append(action)
    if target_type:
        where.append("target_type=?")
        params.append(target_type)
    if target_id:
        where.append("target_id=?")
        params.append(target_id)
    predicate = " AND ".join(where)
    total = int(db.execute(
        f"SELECT COUNT(*) AS count FROM kg_governance_audit WHERE {predicate}", tuple(params),
    ).fetchone()["count"])
    rows = db.execute(
        "SELECT id,action,target_type,target_id,actor_id,before_json,after_json,reason,created_at "
        f"FROM kg_governance_audit WHERE {predicate} "
        "ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()
    return {
        "items": [
            {
                "id": str(row["id"]),
                "action": row["action"],
                "target_type": row["target_type"],
                "target_id": str(row["target_id"]),
                "actor_id": str(row["actor_id"]) if row["actor_id"] else None,
                "before": row["before_json"] or {},
                "after": row["after_json"] or {},
                "reason": row["reason"],
                "created_at": _iso(row["created_at"]),
            }
            for row in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }

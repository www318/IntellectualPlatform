"""KG-12 Agent 图谱工具。

这些工具是 Agent 访问企业图谱的唯一入口：全部复用 KG-07 的
:mod:`services.api.graph_query` 与 KG-06 的 :mod:`services.api.graph_acl`，
以运行态的 ``tenant_id`` / ``user_id`` 做对象级 ACL，不提供任意 SQL，也不允许
Agent 以管理员身份绕过文档权限。

工具契约同时用于三处：``/api/agent/tools`` 发现、``tool_definitions`` 绑定与
运行时分发，避免三份定义漂移。
"""
from __future__ import annotations

import uuid
from typing import Any

from services.api import graph_query

KG_SEARCH_ENTITIES = "kg_search_entities"
KG_GET_ENTITY = "kg_get_entity"
KG_GET_NEIGHBORS = "kg_get_neighbors"
KG_QUERY_RELATIONSHIPS = "kg_query_relationships"
KG_FIND_PATHS = "kg_find_paths"
KG_GET_EVIDENCE = "kg_get_evidence"
KG_GRAPH_RETRIEVE = "kg_graph_retrieve"

KG_TOOL_NAMES = frozenset({
    KG_SEARCH_ENTITIES, KG_GET_ENTITY, KG_GET_NEIGHBORS,
    KG_QUERY_RELATIONSHIPS, KG_FIND_PATHS, KG_GET_EVIDENCE, KG_GRAPH_RETRIEVE,
})

KG_TOOL_DESCRIPTIONS: dict[str, str] = {
    KG_SEARCH_ENTITIES: (
        "Search enterprise knowledge-graph entities visible to the current user, "
        "optionally filtered by entity type. 实体检索：按名称/别名搜索企业实体"
    ),
    KG_GET_ENTITY: (
        "Get one entity's attributes, aliases, visible sources and relationship count. "
        "实体详情：属性、别名与可见来源"
    ),
    KG_GET_NEIGHBORS: (
        "List one-hop neighbours of an entity with relation type, direction and evidence count. "
        "相邻实体：查看一跳关系"
    ),
    KG_QUERY_RELATIONSHIPS: (
        "Query relationships by entity, relation type, status or valid time. "
        "关系检索：按实体/类型/时间过滤"
    ),
    KG_FIND_PATHS: (
        "Find bounded multi-hop paths between two entities, with relation path for each hop. "
        "多跳路径：解释实体之间如何关联"
    ),
    KG_GET_EVIDENCE: (
        "Get one relation evidence record with its source document, page and excerpt. "
        "证据查询：返回来源文档、页码与原文摘录"
    ),
    KG_GRAPH_RETRIEVE: (
        "GraphRAG retrieval across the current knowledge base: passages, citations and a local "
        "community summary. 图谱增强检索：多跳关系 + 证据引用 + 社区摘要"
    ),
}

_ENTITY_ID = {"type": "string", "minLength": 8, "maxLength": 64}
_RELATION_TYPES = {
    "type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 80},
    "maxItems": 10,
}

KG_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    KG_SEARCH_ENTITIES: {
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": 200},
            "entity_type": _RELATION_TYPES,
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            "offset": {"type": "integer", "minimum": 0},
        },
        "additionalProperties": False,
    },
    KG_GET_ENTITY: {
        "type": "object",
        "properties": {"entity_id": _ENTITY_ID},
        "required": ["entity_id"],
        "additionalProperties": False,
    },
    KG_GET_NEIGHBORS: {
        "type": "object",
        "properties": {
            "entity_id": _ENTITY_ID,
            "direction": {"type": "string", "enum": ["both", "out", "in"]},
            "relation_type": _RELATION_TYPES,
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        },
        "required": ["entity_id"],
        "additionalProperties": False,
    },
    KG_QUERY_RELATIONSHIPS: {
        "type": "object",
        "properties": {
            "entity_id": _ENTITY_ID,
            "relation_type": _RELATION_TYPES,
            "status": {"type": "string", "enum": ["ACTIVE", "SUPERSEDED", "RETRACTED", "ALL"]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            "offset": {"type": "integer", "minimum": 0},
        },
        "additionalProperties": False,
    },
    KG_FIND_PATHS: {
        "type": "object",
        "properties": {
            "from_entity_id": _ENTITY_ID,
            "to_entity_id": _ENTITY_ID,
            "max_depth": {"type": "integer", "minimum": 1, "maximum": 5},
            "max_paths": {"type": "integer", "minimum": 1, "maximum": 10},
            "relation_type": _RELATION_TYPES,
        },
        "required": ["from_entity_id", "to_entity_id"],
        "additionalProperties": False,
    },
    KG_GET_EVIDENCE: {
        "type": "object",
        "properties": {"evidence_id": _ENTITY_ID},
        "required": ["evidence_id"],
        "additionalProperties": False,
    },
    KG_GRAPH_RETRIEVE: {
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 2, "maxLength": 2000},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
}


def _uuid(value: Any, field: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as error:
        raise ValueError(f"{field} must be a UUID") from error


def _limit(value: Any, default: int, maximum: int) -> int:
    try:
        return max(1, min(int(value), maximum))
    except (TypeError, ValueError):
        return default


def run_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    db,
    tenant_id: str,
    user_id: str | None,
    knowledge_base_id: str | None = None,
) -> dict[str, Any]:
    """执行一个图谱工具；``admin`` 永远为 False，Agent 不获得管理旁路。"""
    if name == KG_SEARCH_ENTITIES:
        result = graph_query.list_entities(
            db, tenant_id, user_id,
            query=str(arguments.get("query") or "").strip() or None,
            entity_types=arguments.get("entity_type") or None,
            limit=_limit(arguments.get("limit"), 20, 50),
            offset=max(0, int(arguments.get("offset") or 0)),
        )
        return {"items": result["items"], "total": result["total"]}

    if name == KG_GET_ENTITY:
        entity = graph_query.get_entity(
            db, tenant_id, user_id, _uuid(arguments.get("entity_id"), "entity_id"),
        )
        return {"found": entity is not None, "entity": entity}

    if name == KG_GET_NEIGHBORS:
        result = graph_query.neighbors(
            db, tenant_id, user_id, _uuid(arguments.get("entity_id"), "entity_id"),
            direction=str(arguments.get("direction") or "both"),
            relation_types=arguments.get("relation_type") or None,
            limit=_limit(arguments.get("limit"), 50, 100),
        )
        return {"found": result is not None, "neighbors": result}

    if name == KG_QUERY_RELATIONSHIPS:
        entity_id = arguments.get("entity_id")
        return graph_query.list_relationships(
            db, tenant_id, user_id,
            entity_id=_uuid(entity_id, "entity_id") if entity_id else None,
            relation_types=arguments.get("relation_type") or None,
            status=str(arguments.get("status") or "ACTIVE"),
            limit=_limit(arguments.get("limit"), 50, 100),
            offset=max(0, int(arguments.get("offset") or 0)),
        )

    if name == KG_FIND_PATHS:
        result = graph_query.paths(
            db, tenant_id, user_id,
            _uuid(arguments.get("from_entity_id"), "from_entity_id"),
            _uuid(arguments.get("to_entity_id"), "to_entity_id"),
            max_depth=_limit(arguments.get("max_depth"), 4, 5),
            max_paths=_limit(arguments.get("max_paths"), 5, 10),
            relation_types=arguments.get("relation_type") or None,
        )
        return {"found": result is not None, "paths": result}

    if name == KG_GET_EVIDENCE:
        evidence = graph_query.get_evidence(
            db, tenant_id, user_id, _uuid(arguments.get("evidence_id"), "evidence_id"),
        )
        return {"found": evidence is not None, "evidence": evidence}

    if name == KG_GRAPH_RETRIEVE:
        from services.api import graph_retrieval
        from services.api.hybrid_retrieval import retrieve

        query = str(arguments.get("query") or "").strip()
        if not query:
            raise ValueError("query is required")
        if not knowledge_base_id:
            raise ValueError("kg_graph_retrieve requires an active knowledge base")
        limit = _limit(arguments.get("limit"), 6, 20)
        hits = retrieve(
            db, tenant_id, knowledge_base_id, query, limit, user_id=user_id,
        )
        summary = graph_retrieval.community_summary(
            db, tenant_id, knowledge_base_id, query, user_id=user_id,
            document_ids=[str(hit.get("document_id")) for hit in hits if hit.get("document_id")],
        )
        return {
            "query": query,
            "passages": [
                {
                    "document_id": str(hit.get("document_id") or ""),
                    "filename": hit.get("filename", ""),
                    "version": hit.get("version", 1),
                    "chunk_index": hit.get("chunk_index", 0),
                    "page_start": hit.get("page_start"),
                    "page_end": hit.get("page_end"),
                    "text": str(hit.get("text") or "")[:1200],
                    "score": hit.get("score"),
                    "graph_context": hit.get("graph_context"),
                    "graph_evidence": hit.get("graph_evidence", []),
                }
                for hit in hits
            ],
            "community_summary": summary,
        }

    raise ValueError(f"Unknown knowledge graph tool: {name}")

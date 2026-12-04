"""KG-06 图谱授权服务：节点、关系与证据三级 ACL。

继承链 ``Tenant → Knowledge Base → Document → Evidence → Entity/Relationship``
最终落在文档 ACL 上：任何一条知识只有在至少一个来源文档对当前用户可见时
才可见（``∃ source: can_read``），返回的证据、别名与属性再逐条按来源过滤。

规则：

* **fail-closed**。ACL 查询异常、id 非法、关系没有可追溯证据时一律不可见；
  管理员也只在本租户内放行。
* **逐跳过滤**。多跳查询每一层关系都调用本模块，不能先取全图再隐藏。
* **不泄露不存在性**。关系可见性按“至少一条可见证据”判断，但返回的证据
  只包含可见文档，不返回隐藏来源的文件名、摘要、数量或引用位置。
* **权限重算**。可见性在查询时由当前文档 ACL 计算，权限撤销立即生效；
  ``recalculate_visibility`` 额外重算关系状态并写治理审计。
"""
from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterable
from typing import Any

from services.api.document_acl import visible_document_ids
from services.api.entity_acl import (
    entity_source_document_ids,
    visible_alias_ids,
    visible_entity_ids,
)
from services.api.entity_resolution import recompute_relation_status

logger = logging.getLogger("ipx.knowledge_graph.acl")

ACL_RECALC_EVENT_TYPE = "ipx.knowledge_graph.acl_recalculation_requested.v1"


def _normalize_ids(values: Iterable[str] | None) -> list[str] | None:
    """UUID 列表；含非法值时返回 ``None``（调用方按不可见处理）。"""
    if values is None:
        return None
    try:
        return list(dict.fromkeys(str(uuid.UUID(str(value))) for value in values if value))
    except (TypeError, ValueError, AttributeError):
        return None


def _relation_rows(db, tenant_id: str, relation_ids: list[str] | None):
    sql = (
        "SELECT id,source_entity_id,target_entity_id,relation,status "
        "FROM entity_relations WHERE tenant_id=?"
    )
    params: list[Any] = [tenant_id]
    if relation_ids is not None:
        if not relation_ids:
            return []
        sql += " AND id = ANY(string_to_array(?, ',')::uuid[])"
        params.append(",".join(relation_ids))
    return [dict(row) for row in db.execute(sql, params).fetchall()]


def _active_evidence(db, tenant_id: str, relation_ids: list[str]):
    if not relation_ids:
        return []
    rows = db.execute(
        "SELECT relation_id,document_id FROM entity_relation_evidence "
        "WHERE tenant_id=? AND status='ACTIVE' "
        "AND relation_id = ANY(string_to_array(?, ',')::uuid[])",
        (tenant_id, ",".join(relation_ids)),
    ).fetchall()
    return [
        {"relation_id": str(row["relation_id"]), "document_id": str(row["document_id"])}
        for row in rows
    ]


def filter_visible_nodes(
    db,
    tenant_id: str,
    user_id: str | None,
    entity_ids: Iterable[str] | None,
    *,
    admin: bool = False,
) -> set[str]:
    """可见节点集合；直接复用实体来源 ACL。"""
    if entity_ids is None:
        return visible_entity_ids(db, tenant_id, user_id, None, admin=admin)
    requested = _normalize_ids(list(entity_ids))
    if requested is None:
        return set()
    return visible_entity_ids(db, tenant_id, user_id, requested, admin=admin)


def filter_visible_edges(
    db,
    tenant_id: str,
    user_id: str | None,
    relation_ids: Iterable[str] | None,
    *,
    admin: bool = False,
) -> set[str]:
    """可见关系集合：至少一条可见证据，且两端实体都可见。"""
    if relation_ids is None:
        requested = None
    else:
        requested = _normalize_ids(relation_ids)
        if requested is None:
            return set()
    try:
        relations = _relation_rows(db, tenant_id, requested)
        if not relations:
            return set()
        ids = [str(row["id"]) for row in relations]
        if admin:
            return set(ids)
        evidence = _active_evidence(db, tenant_id, ids)
        if not evidence:
            return set()
        visible_docs = visible_document_ids(
            db, tenant_id, user_id, {item["document_id"] for item in evidence},
        )
        candidates = {
            item["relation_id"] for item in evidence
            if item["document_id"] in visible_docs
        }
        if not candidates:
            return set()
        endpoints = {
            str(row[key])
            for row in relations
            if str(row["id"]) in candidates
            for key in ("source_entity_id", "target_entity_id")
        }
        visible_entities = visible_entity_ids(db, tenant_id, user_id, endpoints)
        return {
            str(row["id"]) for row in relations
            if str(row["id"]) in candidates
            and str(row["source_entity_id"]) in visible_entities
            and str(row["target_entity_id"]) in visible_entities
        }
    except Exception:
        logger.warning("graph relation ACL evaluation failed; denying access", exc_info=True)
        return set()


def visible_evidence(
    db,
    tenant_id: str,
    user_id: str | None,
    evidence_rows: Iterable[Any],
    *,
    admin: bool = False,
) -> list[dict]:
    """按来源文档过滤证据行；只返回可见文档的证据。"""
    rows = [dict(row) for row in evidence_rows]
    if not rows:
        return []
    if admin:
        return rows
    try:
        visible_docs = visible_document_ids(
            db, tenant_id, user_id,
            {str(row.get("document_id")) for row in rows if row.get("document_id")},
        )
    except Exception:
        logger.warning("graph evidence ACL evaluation failed; denying access", exc_info=True)
        return []
    return [row for row in rows if str(row.get("document_id")) in visible_docs]


def can_read_entity(
    db, tenant_id: str, user_id: str | None, entity_id: str, *, admin: bool = False,
) -> bool:
    return entity_id in filter_visible_nodes(db, tenant_id, user_id, [entity_id], admin=admin)


def can_read_alias(
    db,
    tenant_id: str,
    user_id: str | None,
    entity_id: str,
    alias: str,
    *,
    admin: bool = False,
) -> bool:
    try:
        return alias in visible_alias_ids(db, tenant_id, user_id, [entity_id], admin=admin)
    except Exception:
        return False


def can_read_relationship(
    db, tenant_id: str, user_id: str | None, relation_id: str, *, admin: bool = False,
) -> bool:
    return relation_id in filter_visible_edges(db, tenant_id, user_id, [relation_id], admin=admin)


def can_read_evidence(
    db, tenant_id: str, user_id: str | None, evidence_id: str, *, admin: bool = False,
) -> bool:
    row = db.execute(
        "SELECT document_id FROM entity_relation_evidence WHERE tenant_id=? AND id=?",
        (tenant_id, evidence_id),
    ).fetchone()
    if row is None:
        return False
    return bool(
        visible_evidence(
            db, tenant_id, user_id, [{"document_id": row["document_id"]}], admin=admin,
        )
    )


def get_effective_permissions(
    db,
    tenant_id: str,
    user_id: str | None,
    entity_id: str,
    *,
    admin: bool = False,
) -> dict[str, Any]:
    """实体当前用户的有效权限；只描述可见来源，不暴露隐藏来源数量。"""
    row = db.execute(
        "SELECT id,name,entity_type,status FROM entities WHERE tenant_id=? AND id=?",
        (tenant_id, entity_id),
    ).fetchone()
    if row is None:
        return {"entity_id": entity_id, "can_read": False}
    if not can_read_entity(db, tenant_id, user_id, entity_id, admin=admin):
        return {"entity_id": entity_id, "can_read": False}
    source_ids = entity_source_document_ids(db, tenant_id, entity_id)
    if admin:
        visible_docs = source_ids
    else:
        visible_docs = visible_document_ids(db, tenant_id, user_id, source_ids)
    sources: list[dict[str, Any]] = []
    if visible_docs:
        rows = db.execute(
            "SELECT id,filename FROM documents WHERE tenant_id=? "
            "AND id = ANY(string_to_array(?, ',')::uuid[])",
            (tenant_id, ",".join(sorted(visible_docs))),
        ).fetchall()
        sources = [
            {"document_id": str(item["id"]), "filename": item["filename"]}
            for item in rows
        ]
    aliases = visible_alias_ids(db, tenant_id, user_id, [entity_id], admin=admin)
    return {
        "entity_id": str(row["id"]),
        "name": row["name"],
        "entity_type": row["entity_type"],
        "status": row["status"],
        "can_read": True,
        "visible_aliases": sorted(aliases),
        "visible_sources": sources,
    }


def _audit(
    db, tenant_id: str, actor_id: str | None, action: str, payload: dict, reason: str,
) -> None:
    db.execute(
        "INSERT INTO kg_governance_audit"
        "(id,tenant_id,action,target_type,target_id,actor_id,before_json,after_json,reason) "
        "VALUES(?,?,?,'tenant',?,?,?::jsonb,?::jsonb,?)",
        (
            str(uuid.uuid4()), tenant_id, action, tenant_id, actor_id,
            json.dumps({}, ensure_ascii=False),
            json.dumps(payload, ensure_ascii=False, default=str),
            reason,
        ),
    )


def recalculate_visibility(
    db,
    tenant_id: str,
    *,
    actor_id: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """按证据集合重算关系状态并写审计（权限撤销/文档删除后的补偿）。"""
    rows = db.execute(
        "SELECT r.id,r.status,"
        "EXISTS(SELECT 1 FROM entity_relation_evidence e "
        "WHERE e.tenant_id=r.tenant_id AND e.relation_id=r.id) AS had_evidence "
        "FROM entity_relations r WHERE r.tenant_id=?",
        (tenant_id,),
    ).fetchall()
    changed = retracted = 0
    for row in rows:
        status = recompute_relation_status(
            db, tenant_id, str(row["id"]), had_evidence=bool(row["had_evidence"]),
        )
        if status == row["status"]:
            continue
        changed += 1
        if status == "RETRACTED":
            retracted += 1
    result = {
        "relations": len(rows),
        "changed": changed,
        "retracted": retracted,
        "reason": reason,
    }
    _audit(db, tenant_id, actor_id, "knowledge_graph.acl.recalculate", result, reason)
    db.commit()
    return result


def enqueue_recalculation(
    db, tenant_id: str, *, reason: str = "", actor_id: str | None = None,
) -> bool:
    """把权限重算请求写入 outbox，由图谱 worker 异步执行。"""
    payload = {"tenant_id": tenant_id, "reason": reason, "actor_id": actor_id}
    try:
        db.execute("SAVEPOINT kg_acl_recalculation")
        try:
            db.execute(
                "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
                "VALUES(?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()), tenant_id, "tenant", tenant_id,
                    ACL_RECALC_EVENT_TYPE, payload,
                ),
            )
        except Exception:
            db.execute("ROLLBACK TO SAVEPOINT kg_acl_recalculation")
            raise
        db.execute("RELEASE SAVEPOINT kg_acl_recalculation")
        return True
    except Exception:
        logger.warning("acl recalculation enqueue failed tenant=%s", tenant_id, exc_info=True)
        return False

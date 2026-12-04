"""KG-13-03 来源解析与访问校验。

Provenance 本身**不赋予**访问源数据的权限：这里只回答“来源是否存在”和
“当前调用者是否有权访问该来源”。Conversation / Run / Memory 属于用户私有数据，
即使是租户管理员也不通过 Provenance 获得其内容访问权。
"""
from __future__ import annotations

from typing import Any

from services.api import graph_acl
from services.api.document_acl import visible_document_ids
from services.knowledge_graph.memory_integration import provenance_policy


def _row(db, sql: str, params: tuple):
    return db.execute(sql, params).fetchone()


def resolve_source(
    db,
    tenant_id: str,
    source_type: str,
    source_id: str,
    *,
    user_id: str | None = None,
    admin: bool = False,
) -> dict[str, Any]:
    """返回来源的可见性描述：exists / owner_id / accessible / version / label。"""
    source_type = provenance_policy.normalize_source_type(source_type)
    caller = str(user_id) if user_id else None

    if source_type == "MEMORY":
        row = _row(
            db,
            "SELECT id,user_id,status FROM agent_memories WHERE tenant_id=? AND id=?",
            (tenant_id, source_id),
        )
        owner = str(row["user_id"]) if row else None
        return {
            "exists": row is not None,
            "owner_id": owner,
            "accessible": bool(row) and owner == caller,
            "version": None,
            "label": "memory",
        }

    if source_type == "CONVERSATION":
        row = _row(
            db,
            "SELECT id,user_id,title FROM agent_conversations WHERE tenant_id=? AND id=?",
            (tenant_id, source_id),
        )
        owner = str(row["user_id"]) if row else None
        return {
            "exists": row is not None,
            "owner_id": owner,
            "accessible": bool(row) and owner == caller,
            "version": None,
            "label": row["title"] if row else "",
        }

    if source_type == "RUN":
        row = _row(
            db,
            "SELECT id,user_id,question FROM agent_runs WHERE tenant_id=? AND id=?",
            (tenant_id, source_id),
        )
        owner = str(row["user_id"]) if row and row["user_id"] else None
        return {
            "exists": row is not None,
            "owner_id": owner,
            "accessible": bool(row) and owner == caller,
            "version": None,
            "label": row["question"] if row else "",
        }

    if source_type == "DOCUMENT":
        row = _row(
            db,
            "SELECT id,filename,version FROM documents WHERE tenant_id=? AND id=?",
            (tenant_id, source_id),
        )
        if row is None:
            return {
                "exists": False, "owner_id": None, "accessible": False,
                "version": None, "label": "",
            }
        if admin:
            accessible = True
        else:
            try:
                accessible = str(source_id) in visible_document_ids(
                    db, tenant_id, user_id, {str(source_id)},
                )
            except Exception:
                accessible = False
        return {
            "exists": True,
            "owner_id": None,
            "accessible": accessible,
            "version": int(row["version"]),
            "label": row["filename"],
        }

    # GRAPH_EVIDENCE
    row = _row(
        db,
        "SELECT id,relation_id,document_id FROM entity_relation_evidence "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, source_id),
    )
    if row is None:
        return {
            "exists": False, "owner_id": None, "accessible": False,
            "version": None, "label": "",
        }
    accessible = graph_acl.can_read_evidence(
        db, tenant_id, user_id, str(source_id), admin=admin,
    )
    return {
        "exists": True,
        "owner_id": None,
        "accessible": accessible,
        "version": None,
        "label": str(row["relation_id"]),
    }


def verify_source_access(
    db,
    tenant_id: str,
    source_type: str,
    source_id: str,
    *,
    user_id: str | None = None,
    admin: bool = False,
) -> dict[str, Any]:
    """统一入口：来源是否存在、调用者是否有权访问。"""
    resolved = resolve_source(
        db, tenant_id, source_type, source_id, user_id=user_id, admin=admin,
    )
    return {
        "source_type": provenance_policy.normalize_source_type(source_type),
        "source_id": str(source_id),
        "exists": resolved["exists"],
        "accessible": resolved["accessible"],
        "owner_id": resolved["owner_id"],
    }

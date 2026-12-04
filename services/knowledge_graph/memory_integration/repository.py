"""KG-13 映射层的 SQL 读写（不含业务判断）。"""
from __future__ import annotations

import json
import uuid
from typing import Any

LINK_COLUMNS = (
    "id,tenant_id,memory_id,entity_id,link_type,confidence,status,match_basis,"
    "matched_value,evidence_ref,created_by,created_at,updated_at,superseded_by"
)
_UPDATABLE = {"status", "superseded_by", "evidence_ref", "confidence", "updated_at"}


def _join(values: Any) -> str:
    return ",".join(sorted({str(value) for value in values if value}))


def fetch_memory(db, tenant_id: str, memory_id: str):
    return db.execute(
        "SELECT id,tenant_id,user_id,agent_id,kind,content,status,expires_at,confidence "
        "FROM agent_memories WHERE tenant_id=? AND id=?",
        (tenant_id, memory_id),
    ).fetchone()


def fetch_entity(db, tenant_id: str, entity_id: str):
    return db.execute(
        "SELECT id,tenant_id,name,entity_type,status,merged_into_id "
        "FROM entities WHERE tenant_id=? AND id=?",
        (tenant_id, entity_id),
    ).fetchone()


def canonical_entity(
    db, tenant_id: str, entity_id: str, *, max_hops: int = 8,
) -> tuple[str, str]:
    """沿 ``merged_into_id`` 解析规范实体；返回 ``(canonical_id, original_id)``。"""
    current = entity_id
    for _ in range(max_hops):
        row = fetch_entity(db, tenant_id, current)
        if row is None:
            break
        merged_into = row["merged_into_id"]
        if not merged_into or str(merged_into) == current:
            break
        current = str(merged_into)
    return current, entity_id


def find_active_link(db, tenant_id: str, memory_id: str, entity_id: str):
    return db.execute(
        f"SELECT {LINK_COLUMNS} FROM memory_entity_links "
        "WHERE tenant_id=? AND memory_id=? AND entity_id=? "
        "AND status IN ('PENDING','CONFIRMED')",
        (tenant_id, memory_id, entity_id),
    ).fetchone()


def fetch_link(db, tenant_id: str, link_id: str):
    return db.execute(
        f"SELECT {LINK_COLUMNS} FROM memory_entity_links WHERE tenant_id=? AND id=?",
        (tenant_id, link_id),
    ).fetchone()


def insert_link(
    db,
    tenant_id: str,
    *,
    memory_id: str,
    entity_id: str,
    link_type: str,
    confidence: float,
    status: str,
    match_basis: str,
    matched_value: str,
    evidence_ref: str | None,
    created_by: str | None,
):
    link_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO memory_entity_links"
        "(id,tenant_id,memory_id,entity_id,link_type,confidence,status,match_basis,"
        "matched_value,evidence_ref,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            link_id, tenant_id, memory_id, entity_id, link_type, confidence, status,
            match_basis, matched_value, evidence_ref, created_by,
        ),
    )
    return fetch_link(db, tenant_id, link_id)


def update_link(db, tenant_id: str, link_id: str, **columns: Any):
    updates = {key: value for key, value in columns.items() if key in _UPDATABLE}
    if not updates:
        return fetch_link(db, tenant_id, link_id)
    assignments = ",".join(f"{key}=?" for key in updates)
    db.execute(
        f"UPDATE memory_entity_links SET {assignments} WHERE tenant_id=? AND id=?",
        (*updates.values(), tenant_id, link_id),
    )
    return fetch_link(db, tenant_id, link_id)


def list_links(
    db,
    tenant_id: str,
    *,
    memory_id: str | None = None,
    entity_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Any], int]:
    where = ["tenant_id=?"]
    params: list[Any] = [tenant_id]
    if memory_id:
        where.append("memory_id=?")
        params.append(memory_id)
    if entity_id:
        where.append("entity_id=?")
        params.append(entity_id)
    if status and status != "ALL":
        where.append("status=?")
        params.append(status)
    predicate = " AND ".join(where)
    total = int(db.execute(
        f"SELECT COUNT(*) AS count FROM memory_entity_links WHERE {predicate}",
        tuple(params),
    ).fetchone()["count"])
    rows = db.execute(
        f"SELECT {LINK_COLUMNS} FROM memory_entity_links WHERE {predicate} "
        "ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()
    return [dict(row) for row in rows], total


def entity_briefs(db, tenant_id: str, entity_ids: Any) -> dict[str, dict]:
    ids = _join(entity_ids)
    if not ids:
        return {}
    rows = db.execute(
        "SELECT id,name,entity_type,status FROM entities WHERE tenant_id=? "
        "AND id = ANY(string_to_array(?, ',')::uuid[])",
        (tenant_id, ids),
    ).fetchall()
    return {
        str(row["id"]): {
            "id": str(row["id"]),
            "name": row["name"],
            "entity_type": row["entity_type"],
            "status": row["status"],
        }
        for row in rows
    }


def memory_briefs(db, tenant_id: str, memory_ids: Any) -> dict[str, dict]:
    ids = _join(memory_ids)
    if not ids:
        return {}
    rows = db.execute(
        "SELECT id,user_id,kind,content,status FROM agent_memories WHERE tenant_id=? "
        "AND id = ANY(string_to_array(?, ',')::uuid[])",
        (tenant_id, ids),
    ).fetchall()
    return {
        str(row["id"]): {
            "id": str(row["id"]),
            "user_id": str(row["user_id"]),
            "kind": row["kind"],
            "content": row["content"],
            "status": row["status"],
        }
        for row in rows
    }


def write_audit(
    db,
    tenant_id: str,
    actor_id: str | None,
    action: str,
    target_id: str,
    before: dict,
    after: dict,
    reason: str = "",
) -> None:
    """复用 kg_governance_audit，不新建审计表。"""
    db.execute(
        "INSERT INTO kg_governance_audit"
        "(id,tenant_id,action,target_type,target_id,actor_id,before_json,after_json,reason) "
        "VALUES(?,?,?,'memory_entity_link',?,?,?::jsonb,?::jsonb,?)",
        (
            str(uuid.uuid4()), tenant_id, action, target_id, actor_id,
            json.dumps(before, ensure_ascii=False, default=str),
            json.dumps(after, ensure_ascii=False, default=str),
            reason,
        ),
    )

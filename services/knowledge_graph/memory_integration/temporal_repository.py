"""KG-13-04 时间查询的 SQL 适配层（不新建历史存储）。

审计结论（详见 docs/knowledge-graph/kg-13-temporal-model.md）：

* ``facts`` 是图谱事实的**权威双时态存储**（valid_*/tx_* + status），历史完整；
* ``entity_relations`` 只是当前投影：``valid_*/tx_*`` 列存在，但现有写入路径
  只维护 ``status`` 与 ``version``，因此**不能**从关系行伪造历史；
* ``agent_memories`` 的 ``tx_*`` 与 ``superseded_by`` 由写入路径维护，
  ``valid_to`` 目前保持开放（记忆自记录起持续有效）。
"""
from __future__ import annotations

from typing import Any

MEMORY_COLUMNS = (
    "id,user_id,kind,content,status,confidence,valid_from,valid_to,tx_from,tx_to,"
    "superseded_by,created_at"
)
FACT_COLUMNS = (
    "id,subject_entity_id,predicate,object_entity_id,object_literal,valid_from,"
    "valid_to,tx_from,tx_to,status,confidence,extractor"
)
RELATION_COLUMNS = (
    "id,source_entity_id,target_entity_id,relation,status,confidence,weight,version,"
    "valid_from,valid_to,tx_from,tx_to"
)


def _join(values: Any) -> str:
    return ",".join(sorted({str(value) for value in values if value}))


def memory_rows(
    db, tenant_id: str, *, user_id: str, memory_ids: list[str] | None,
    valid_at, known_at, limit: int = 100,
) -> list[dict]:
    clauses = [
        "tenant_id=?", "user_id=?",
        "valid_from <= ? AND (valid_to IS NULL OR ? < valid_to)",
        "tx_from <= ? AND (tx_to IS NULL OR ? < tx_to)",
        "status <> 'deleted'",
    ]
    params: list[Any] = [tenant_id, user_id, valid_at, valid_at, known_at, known_at]
    if memory_ids is not None:
        ids = _join(memory_ids)
        if not ids:
            return []
        clauses.append("id = ANY(string_to_array(?, ',')::uuid[])")
        params.append(ids)
    params.append(limit)
    rows = db.execute(
        f"SELECT {MEMORY_COLUMNS} FROM agent_memories WHERE {' AND '.join(clauses)} "
        "ORDER BY tx_from DESC, id LIMIT ?",
        tuple(params),
    ).fetchall()
    return [dict(row) for row in rows]


def memory_chain(db, tenant_id: str, memory_id: str, *, max_hops: int = 20) -> list[dict]:
    """沿 ``superseded_by`` 双向收集一条记忆的全部版本。"""
    collected: dict[str, dict] = {}
    frontier: set[str] = {str(memory_id)}
    for _ in range(max_hops):
        ids = _join(frontier)
        if not ids:
            break
        rows = db.execute(
            f"SELECT {MEMORY_COLUMNS} FROM agent_memories WHERE tenant_id=? "
            "AND (id = ANY(string_to_array(?, ',')::uuid[]) "
            "OR superseded_by = ANY(string_to_array(?, ',')::uuid[]))",
            (tenant_id, ids, ids),
        ).fetchall()
        discovered: set[str] = set()
        for row in rows:
            row_id = str(row["id"])
            if row_id not in collected:
                collected[row_id] = dict(row)
                discovered.add(row_id)
            if row["superseded_by"]:
                discovered.add(str(row["superseded_by"]))
        frontier = discovered - set(collected)
        if not frontier:
            break
    return sorted(collected.values(), key=lambda item: (item["tx_from"], str(item["id"])))


def fact_rows(
    db, tenant_id: str, *, entity_id: str | None, valid_at, known_at,
    limit: int = 200, include_retracted: bool = False,
) -> list[dict]:
    clauses = [
        "tenant_id=?",
        "valid_from <= ? AND (valid_to IS NULL OR ? < valid_to)",
        "tx_from <= ? AND (tx_to IS NULL OR ? < tx_to)",
    ]
    params: list[Any] = [tenant_id, valid_at, valid_at, known_at, known_at]
    if not include_retracted:
        clauses.append("status <> 'retracted'")
    if entity_id:
        clauses.append("(subject_entity_id=? OR object_entity_id=?)")
        params.extend([entity_id, entity_id])
    params.append(limit)
    rows = db.execute(
        f"SELECT {FACT_COLUMNS} FROM facts WHERE {' AND '.join(clauses)} "
        "ORDER BY valid_from DESC, id LIMIT ?",
        tuple(params),
    ).fetchall()
    return [dict(row) for row in rows]


def fact_history_rows(db, tenant_id: str, entity_id: str, *, limit: int = 200) -> list[dict]:
    """实体的全部事实版本（含 superseded / retracted），由调用方标注是否有效。"""
    rows = db.execute(
        f"SELECT {FACT_COLUMNS} FROM facts WHERE tenant_id=? "
        "AND (subject_entity_id=? OR object_entity_id=?) "
        "ORDER BY valid_from DESC, tx_from DESC, id LIMIT ?",
        (tenant_id, entity_id, entity_id, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def fact_evidence_documents(db, tenant_id: str, fact_ids: Any) -> dict[str, list[str]]:
    ids = _join(fact_ids)
    if not ids:
        return {}
    rows = db.execute(
        "SELECT fact_id,document_id FROM fact_evidence WHERE tenant_id=? "
        "AND fact_id = ANY(string_to_array(?, ',')::uuid[])",
        (tenant_id, ids),
    ).fetchall()
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(str(row["fact_id"]), []).append(str(row["document_id"]))
    return grouped


def relation_rows(db, tenant_id: str, entity_id: str, *, limit: int = 200) -> list[dict]:
    rows = db.execute(
        f"SELECT {RELATION_COLUMNS} FROM entity_relations WHERE tenant_id=? "
        "AND (source_entity_id=? OR target_entity_id=?) "
        "ORDER BY weight DESC, id LIMIT ?",
        (tenant_id, entity_id, entity_id, limit),
    ).fetchall()
    return [dict(row) for row in rows]

"""时序事实的写入、时间窗口查询与 ACL 过滤。

写入跟随文档索引完成：规则抽取 → 实体 upsert → 事实 + 证据 → 关闭被新事实
取代的旧事实。事实本身不覆盖，``valid_to``/``tx_to`` 只追加。

读取时事实的可见性由证据文档的 ACL 决定：只有全部证据文档对当前用户可见，
该事实才会返回；没有证据的事实默认不返回。
"""
from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime

from services.api.document_acl import visible_document_ids

logger = logging.getLogger("ipx.context")

#: 固定命名空间，保证同一 (租户, 主体, 谓词, 客体, 起始日) 生成同一个事实 id。
_NAMESPACE = uuid.UUID("3f6d3f2e-8f7a-5c1d-9e2b-4a6b8c0d1e2f")


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def extraction_enabled() -> bool:
    return _truthy(os.getenv("IPX_CONTEXT_FACTS", "false"))


def retrieval_enabled() -> bool:
    return _truthy(os.getenv("IPX_CONTEXT_FACTS_RETRIEVAL", "false"))


def _entity_id(db, tenant_id: str, name: str) -> str:
    row = db.execute(
        "SELECT id FROM entities WHERE tenant_id=? AND name=? AND entity_type='term'",
        (tenant_id, name),
    ).fetchone()
    if row:
        return str(row["id"])
    db.execute(
        "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term') "
        "ON CONFLICT (tenant_id,name,entity_type) DO NOTHING",
        (str(uuid.uuid4()), tenant_id, name),
    )
    row = db.execute(
        "SELECT id FROM entities WHERE tenant_id=? AND name=? AND entity_type='term'",
        (tenant_id, name),
    ).fetchone()
    if not row:
        raise RuntimeError(f"could not upsert entity {name!r}")
    return str(row["id"])


def extract_and_store(
    db,
    tenant_id: str,
    document_id: str,
    content: str,
    *,
    default_from: datetime | None = None,
) -> int:
    """抽取并写入一个文档的事实；同一文档的旧证据会先清理，保证可重放。"""
    from packages.context_engine.extractor import extract_facts

    candidates = extract_facts(content, default_from=default_from)
    if not candidates:
        return 0
    # 重新索引同一文档时，先删掉“只由本文档提供证据”的旧事实；
    # 多来源事实保留，仅追加证据。
    db.execute(
        "DELETE FROM facts f WHERE f.tenant_id=? "
        "AND EXISTS (SELECT 1 FROM fact_evidence e WHERE e.fact_id=f.id AND e.tenant_id=? AND e.document_id=?) "
        "AND NOT EXISTS (SELECT 1 FROM fact_evidence e2 WHERE e2.fact_id=f.id AND e2.tenant_id=? AND e2.document_id<>?)",
        (tenant_id, tenant_id, document_id, tenant_id, document_id),
    )
    written = 0
    for candidate in candidates:
        subject_id = _entity_id(db, tenant_id, candidate.subject)
        object_id = _entity_id(db, tenant_id, candidate.object)
        key = (
            f"{tenant_id}|{candidate.subject}|{candidate.predicate}|"
            f"{candidate.object}|{candidate.valid_from.date().isoformat()}"
        )
        fact_id = str(uuid.uuid5(_NAMESPACE, key))
        inserted = db.execute(
            "INSERT INTO facts(id,tenant_id,subject_entity_id,predicate,object_entity_id,object_literal,"
            "valid_from,valid_to,confidence,extractor) "
            "VALUES(?,?,?,?,?,'',?,?,?,'rules-v1') ON CONFLICT (id) DO NOTHING",
            (
                fact_id, tenant_id, subject_id, candidate.predicate, object_id,
                candidate.valid_from, candidate.valid_to, candidate.confidence,
            ),
        ).rowcount
        db.execute(
            "INSERT INTO fact_evidence(tenant_id,fact_id,document_id,quote) VALUES(?,?,?,?) "
            "ON CONFLICT (fact_id, document_id) DO NOTHING",
            (tenant_id, fact_id, document_id, candidate.quote),
        )
        if inserted:
            # 冲突键按谓词的业务语义决定：
            # - RESPONSIBLE_FOR：同一对象同一时间只有一个负责人，主体变化也要关闭旧事实；
            # - HOLDS_POSITION：同一主体同一时间只保留一个职位。
            if candidate.predicate == "RESPONSIBLE_FOR":
                db.execute(
                    "UPDATE facts SET status='superseded', tx_to=now(), "
                    "valid_to = CASE WHEN valid_to IS NULL OR valid_to > ? THEN ? ELSE valid_to END "
                    "WHERE tenant_id=? AND predicate=? AND object_entity_id=? "
                    "AND subject_entity_id<>? AND status='active' AND id<>? AND valid_from < ?",
                    (
                        candidate.valid_from, candidate.valid_from,
                        tenant_id, candidate.predicate, object_id, subject_id, fact_id, candidate.valid_from,
                    ),
                )
            else:
                db.execute(
                    "UPDATE facts SET status='superseded', tx_to=now(), "
                    "valid_to = CASE WHEN valid_to IS NULL OR valid_to > ? THEN ? ELSE valid_to END "
                    "WHERE tenant_id=? AND subject_entity_id=? AND predicate=? "
                    "AND status='active' AND id<>? AND valid_from < ?",
                    (
                        candidate.valid_from, candidate.valid_from,
                        tenant_id, subject_id, candidate.predicate, fact_id, candidate.valid_from,
                    ),
                )
        written += 1
    db.commit()
    return written


def _evidence(db, tenant_id: str, fact_ids: list[str]) -> dict[str, list[dict]]:
    if not fact_ids:
        return {}
    placeholders = ",".join("?" for _ in fact_ids)
    rows = db.execute(
        "SELECT e.fact_id,e.document_id,e.page_start,e.page_end,e.quote,d.filename "
        "FROM fact_evidence e JOIN documents d ON d.id=e.document_id AND d.tenant_id=e.tenant_id "
        f"WHERE e.tenant_id=? AND e.fact_id IN ({placeholders})",
        (tenant_id, *fact_ids),
    ).fetchall()
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(str(row["fact_id"]), []).append({
            "document_id": str(row["document_id"]),
            "filename": row["filename"],
            "page_start": row["page_start"],
            "page_end": row["page_end"],
            "quote": row["quote"],
        })
    return grouped


def list_facts(
    db,
    tenant_id: str,
    user_id: str | None,
    *,
    entity: str | None = None,
    predicate: str | None = None,
    as_of: datetime | None = None,
    limit: int = 50,
) -> list[dict]:
    """当前有效事实；传 ``as_of`` 时按历史有效窗口查询（含已取代事实）。"""
    clauses = ["f.tenant_id=?"]
    params: list = [tenant_id]
    if as_of is not None:
        clauses.append("f.valid_from <= ? AND (f.valid_to IS NULL OR f.valid_to > ?)")
        params.extend([as_of, as_of])
        clauses.append("f.status <> 'retracted'")
    else:
        clauses.append("f.status='active' AND (f.valid_to IS NULL OR f.valid_to > now())")
    if entity:
        clauses.append("(s.name=? OR o.name=?)")
        params.extend([entity, entity])
    if predicate:
        clauses.append("f.predicate=?")
        params.append(predicate)
    rows = db.execute(
        "SELECT f.id,f.predicate,f.valid_from,f.valid_to,f.status,f.confidence,"
        "s.name AS subject,o.name AS object "
        "FROM facts f JOIN entities s ON s.id=f.subject_entity_id "
        "LEFT JOIN entities o ON o.id=f.object_entity_id "
        f"WHERE {' AND '.join(clauses)} ORDER BY f.valid_from DESC, s.name LIMIT ?",
        (*params, limit),
    ).fetchall()
    facts = [dict(row) for row in rows]
    if not facts:
        return []
    evidence = _evidence(db, tenant_id, [str(fact["id"]) for fact in facts])
    visible = visible_document_ids(
        db, tenant_id, user_id,
        {item["document_id"] for items in evidence.values() for item in items},
    )
    result = []
    for fact in facts:
        items = evidence.get(str(fact["id"])) or []
        if not items:
            continue
        # 任意一条证据不可见都不返回，避免事实泄露受限文档的内容。
        if not all(item["document_id"] in visible for item in items):
            continue
        fact["id"] = str(fact["id"])
        fact["evidence"] = items
        result.append(fact)
    return result


def facts_for_question(
    db,
    tenant_id: str,
    user_id: str | None,
    question: str,
    limit: int = 5,
) -> list[str]:
    """把问题里出现的实体对应的当前事实格式化成 LLM 可读的一行一条。"""
    from packages.context_engine.extractor import PREDICATE_LABELS

    rows = db.execute(
        "SELECT name FROM entities WHERE tenant_id=? AND length(name)>=2 "
        "AND ? LIKE '%' || name || '%' ORDER BY length(name) DESC LIMIT 8",
        (tenant_id, question),
    ).fetchall()
    lines: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for fact in list_facts(db, tenant_id, user_id, entity=str(row["name"]), limit=5):
            if fact["id"] in seen:
                continue
            seen.add(fact["id"])
            window = fact["valid_from"].strftime("%Y-%m-%d") + " 起"
            if fact["valid_to"]:
                window += f"，至 {fact['valid_to'].strftime('%Y-%m-%d')}"
            label = PREDICATE_LABELS.get(str(fact["predicate"]), str(fact["predicate"]))
            source = fact["evidence"][0]["filename"]
            lines.append(
                f"{fact['subject']} {label} {fact['object'] or ''}（{window}；来源 {source}）".replace("  ", " ")
            )
            if len(lines) >= limit:
                return lines
    return lines

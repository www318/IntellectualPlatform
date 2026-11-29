"""时序事实的写入、时间窗口查询、实体别名/合并与 ACL 过滤。

写入跟随文档索引完成：规则抽取 → 实体解析（含别名）→ 事实 + 证据 →
关闭被新事实取代的旧事实。事实本身不覆盖，``valid_to``/``tx_to`` 只追加。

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

_FACT_SELECT = (
    "SELECT f.id,f.predicate,f.valid_from,f.valid_to,f.status,f.confidence,"
    "f.subject_entity_id,f.object_entity_id,"
    "s.name AS subject,o.name AS object "
    "FROM facts f JOIN entities s ON s.id=f.subject_entity_id "
    "LEFT JOIN entities o ON o.id=f.object_entity_id "
)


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
    # 别名先于新实体：同一实体的不同写法落到同一个节点。
    row = db.execute(
        "SELECT entity_id FROM entity_aliases WHERE tenant_id=? AND alias=?",
        (tenant_id, name),
    ).fetchone()
    if row:
        return str(row["entity_id"])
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


def add_alias(db, tenant_id: str, entity_id: str, alias: str) -> None:
    alias = alias.strip()
    if not alias:
        raise ValueError("alias is required")
    entity = db.execute("SELECT id FROM entities WHERE tenant_id=? AND id=?", (tenant_id, entity_id)).fetchone()
    if not entity:
        raise LookupError("entity not found")
    current = db.execute(
        "SELECT entity_id FROM entity_aliases WHERE tenant_id=? AND alias=?", (tenant_id, alias)
    ).fetchone()
    if current and str(current["entity_id"]) != str(entity_id):
        raise ValueError("alias already points to another entity")
    db.execute(
        "INSERT INTO entity_aliases(tenant_id,alias,entity_id) VALUES(?,?,?) "
        "ON CONFLICT (tenant_id,alias) DO UPDATE SET entity_id=EXCLUDED.entity_id",
        (tenant_id, alias, entity_id),
    )
    db.commit()


def merge_entities(db, tenant_id: str, target_id: str, source_id: str) -> dict[str, int]:
    """把 source 合并进 target：事实改指向、别名迁移、source 名称登记为别名。"""
    if str(target_id) == str(source_id):
        raise ValueError("cannot merge an entity into itself")
    rows = db.execute(
        "SELECT id,name FROM entities WHERE tenant_id=? AND id IN (?,?)",
        (tenant_id, target_id, source_id),
    ).fetchall()
    if len(rows) != 2:
        raise LookupError("both entities must exist in this tenant")
    names = {str(row["id"]): row["name"] for row in rows}
    source_name = names[str(source_id)]
    facts = db.execute(
        "UPDATE facts SET subject_entity_id=? WHERE tenant_id=? AND subject_entity_id=?",
        (target_id, tenant_id, source_id),
    ).rowcount
    facts += db.execute(
        "UPDATE facts SET object_entity_id=? WHERE tenant_id=? AND object_entity_id=?",
        (target_id, tenant_id, source_id),
    ).rowcount
    db.execute(
        "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) "
        "SELECT tenant_id,document_id,?,weight FROM document_entities WHERE tenant_id=? AND entity_id=? "
        "ON CONFLICT (document_id, entity_id) DO UPDATE SET weight=GREATEST(document_entities.weight, EXCLUDED.weight)",
        (target_id, tenant_id, source_id),
    )
    db.execute("DELETE FROM document_entities WHERE tenant_id=? AND entity_id=?", (tenant_id, source_id))
    db.execute("UPDATE entity_aliases SET entity_id=? WHERE tenant_id=? AND entity_id=?", (target_id, tenant_id, source_id))
    db.execute(
        "INSERT INTO entity_aliases(tenant_id,alias,entity_id) VALUES(?,?,?) "
        "ON CONFLICT (tenant_id,alias) DO UPDATE SET entity_id=EXCLUDED.entity_id",
        (tenant_id, source_name, target_id),
    )
    db.execute("DELETE FROM entities WHERE tenant_id=? AND id=?", (tenant_id, source_id))
    _reconcile_responsibility(db, tenant_id)
    db.commit()
    return {"facts_repointed": facts}


def _reconcile_responsibility(db, tenant_id: str) -> None:
    """合并后同一对象可能出现多个 active 负责人；保留最新，其余写 valid_to。"""
    objects = db.execute(
        "SELECT DISTINCT object_entity_id FROM facts WHERE tenant_id=? "
        "AND predicate='RESPONSIBLE_FOR' AND status='active' AND object_entity_id IS NOT NULL",
        (tenant_id,),
    ).fetchall()
    for row in objects:
        facts = db.execute(
            "SELECT id,valid_from FROM facts WHERE tenant_id=? AND predicate='RESPONSIBLE_FOR' "
            "AND object_entity_id=? AND status='active' ORDER BY valid_from DESC",
            (tenant_id, row["object_entity_id"]),
        ).fetchall()
        if len(facts) < 2:
            continue
        newest = facts[0]["valid_from"]
        for older in facts[1:]:
            db.execute(
                "UPDATE facts SET status='superseded', tx_to=now(), valid_to=? "
                "WHERE id=? AND status='active'",
                (newest, older["id"]),
            )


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


def _visible_facts(db, tenant_id: str, user_id: str | None, rows) -> list[dict]:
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
        fact["subject_entity_id"] = str(fact["subject_entity_id"])
        fact["object_entity_id"] = str(fact["object_entity_id"]) if fact["object_entity_id"] else None
        fact["evidence"] = items
        result.append(fact)
    return result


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
        _FACT_SELECT + f"WHERE {' AND '.join(clauses)} ORDER BY f.valid_from DESC, s.name LIMIT ?",
        (*params, limit),
    ).fetchall()
    return _visible_facts(db, tenant_id, user_id, rows)


def _predecessors(db, tenant_id: str, user_id: str | None, fact: dict, limit: int = 2) -> list[dict]:
    """同一冲突键下、被当前事实取代的旧事实（用于给模型完整的时间线）。"""
    if fact["predicate"] == "RESPONSIBLE_FOR":
        clause, args = "f.predicate=? AND f.object_entity_id=? AND f.subject_entity_id<>?", (
            fact["predicate"], fact["object_entity_id"], fact["subject_entity_id"],
        )
    else:
        clause, args = "f.subject_entity_id=? AND f.predicate=?", (
            fact["subject_entity_id"], fact["predicate"],
        )
    rows = db.execute(
        _FACT_SELECT + f"WHERE f.tenant_id=? AND f.status='superseded' AND {clause} "
        "AND f.id<>? ORDER BY f.valid_from DESC LIMIT ?",
        (tenant_id, *args, fact["id"], limit),
    ).fetchall()
    return _visible_facts(db, tenant_id, user_id, rows)


def _format_fact(fact: dict, *, historical: bool = False) -> str:
    from packages.context_engine.extractor import PREDICATE_LABELS

    label = PREDICATE_LABELS.get(str(fact["predicate"]), str(fact["predicate"]))
    window = fact["valid_from"].strftime("%Y-%m-%d") + " 起"
    if fact["valid_to"]:
        window = (
            fact["valid_from"].strftime("%Y-%m-%d")
            + " 至 " + fact["valid_to"].strftime("%Y-%m-%d")
        )
    source = fact["evidence"][0]["filename"]
    prefix = "此前：" if historical else ""
    suffix = "，已被取代" if historical else ""
    return (
        f"{prefix}{fact['subject']} {label} {fact['object'] or ''}"
        f"（{window}；来源 {source}{suffix}）"
    ).replace("  ", " ")


def _question_entity_names(db, tenant_id: str, question: str) -> list[str]:
    names: list[str] = []
    rows = db.execute(
        "SELECT name FROM entities WHERE tenant_id=? AND length(name)>=2 "
        "AND ? LIKE '%' || name || '%' ORDER BY length(name) DESC LIMIT 8",
        (tenant_id, question),
    ).fetchall()
    names.extend(str(row["name"]) for row in rows)
    alias_rows = db.execute(
        "SELECT e.name FROM entity_aliases a JOIN entities e ON e.id=a.entity_id AND e.tenant_id=a.tenant_id "
        "WHERE a.tenant_id=? AND ? LIKE '%' || a.alias || '%' ORDER BY length(a.alias) DESC LIMIT 8",
        (tenant_id, question),
    ).fetchall()
    for row in alias_rows:
        if str(row["name"]) not in names:
            names.append(str(row["name"]))
    return names


def facts_for_question(
    db,
    tenant_id: str,
    user_id: str | None,
    question: str,
    limit: int = 5,
) -> list[str]:
    """把问题实体对应的当前事实 + 被取代的历史事实格式化成提示词行。"""
    lines: list[str] = []
    seen: set[str] = set()
    for name in _question_entity_names(db, tenant_id, question):
        for fact in list_facts(db, tenant_id, user_id, entity=name, limit=5):
            if fact["id"] in seen:
                continue
            seen.add(fact["id"])
            lines.append(_format_fact(fact))
            for previous in _predecessors(db, tenant_id, user_id, fact):
                key = "history:" + previous["id"]
                if key in seen:
                    continue
                seen.add(key)
                lines.append(_format_fact(previous, historical=True))
            if len(lines) >= limit * 2:
                return lines[:limit * 2]
    return lines[:limit * 2]


def answer_facts(db, tenant_id: str, user_id: str | None, question: str) -> list[str]:
    """问答路径的统一入口；开关关闭或没有用户身份时返回空列表。"""
    if not retrieval_enabled() or not user_id:
        return []
    return facts_for_question(db, tenant_id, user_id, question)

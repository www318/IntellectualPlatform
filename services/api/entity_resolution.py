"""IPX Context Engine Phase 3：实体消歧、关系抽取与图谱查询。

确定性优先：消歧只做规范化精确匹配（大小写/全半角/空白），不做模糊自动
合并——拿不准的别名进发现清单由人确认，避免把"张三"和"张三丰"焊在一起。

事实写入即关系抽取：SPO 事实落库时同步投影一条 ``entity_relations`` 边
（谓词即关系），图谱从"恒空的前向兼容表"变成可查询的派生索引。
"""
from __future__ import annotations

import hashlib
import logging

from packages.context_model.names import MIN_ALIAS_LENGTH, normalize_name  # noqa: F401

logger = logging.getLogger("ipx.context.entities")


def _follow_merged(db, tenant_id: str, entity_id: str) -> str:
    """合并采用软合并：解析到 MERGED 实体时继续指向规范实体。"""
    seen: set[str] = set()
    while entity_id and entity_id not in seen:
        seen.add(entity_id)
        row = db.execute(
            "SELECT status,merged_into_id FROM entities WHERE tenant_id=? AND id=?",
            (tenant_id, entity_id),
        ).fetchone()
        if not row or row["status"] != "MERGED" or not row["merged_into_id"]:
            return entity_id
        entity_id = str(row["merged_into_id"])
    return entity_id


def resolve_entity_id(db, tenant_id: str, name: str) -> str | None:
    """规范化精确消歧：原名 → 别名 → 规范化等值；都没有返回 None。"""
    name = (name or "").strip()
    if not name:
        return None
    row = db.execute(
        "SELECT id FROM entities WHERE tenant_id=? AND name=? AND entity_type='term'",
        (tenant_id, name),
    ).fetchone()
    if row:
        return _follow_merged(db, tenant_id, str(row["id"]))
    row = db.execute(
        "SELECT entity_id FROM entity_aliases WHERE tenant_id=? AND alias=?",
        (tenant_id, name),
    ).fetchone()
    if row:
        return _follow_merged(db, tenant_id, str(row["entity_id"]))
    normalized = normalize_name(name)
    if not normalized:
        return None
    for row in db.execute(
        "SELECT id,name FROM entities WHERE tenant_id=? AND entity_type='term'",
        (tenant_id,),
    ).fetchall():
        if normalize_name(str(row["name"])) == normalized:
            return _follow_merged(db, tenant_id, str(row["id"]))
    for row in db.execute(
        "SELECT a.entity_id,a.alias FROM entity_aliases a WHERE a.tenant_id=?",
        (tenant_id,),
    ).fetchall():
        if normalize_name(str(row["alias"])) == normalized:
            return _follow_merged(db, tenant_id, str(row["entity_id"]))
    return None


def link_fact_relations(
    db,
    tenant_id: str,
    *,
    subject_id: str,
    predicate: str,
    object_id: str | None,
    document_id: str | None = None,
    excerpt: str = "",
    confidence: float = 1.0,
    chunk_id: str | None = None,
    page_start: int | None = None,
    page_end: int | None = None,
    extraction_run_id: str | None = None,
) -> None:
    """把一条 SPO 事实投影为图谱边，并按来源写入关系证据。

    证据是关系状态的唯一依据：同一关系可以有多份文档支撑，删除其中一份
    只移除该来源，不会误删整条边。
    """
    if not object_id or str(subject_id) == str(object_id):
        return
    db.execute(
        "INSERT INTO entity_relations(tenant_id,source_entity_id,target_entity_id,relation,document_id,weight) "
        "VALUES(?,?,?,?,?,1.0) "
        "ON CONFLICT (tenant_id, source_entity_id, target_entity_id, relation) "
        "DO UPDATE SET weight=entity_relations.weight + 0.1",
        (tenant_id, subject_id, object_id, predicate, document_id),
    )
    row = db.execute(
        "SELECT id FROM entity_relations WHERE tenant_id=? AND source_entity_id=? "
        "AND target_entity_id=? AND relation=?",
        (tenant_id, subject_id, object_id, predicate),
    ).fetchone()
    if not row:
        return
    relation_id = str(row["id"])
    if document_id:
        digest = hashlib.sha256(excerpt.encode("utf-8")).hexdigest() if excerpt else ""
        db.execute(
            "INSERT INTO entity_relation_evidence"
            "(tenant_id,relation_id,document_id,chunk_id,extraction_run_id,excerpt,excerpt_hash,"
            "page_start,page_end,confidence) VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (tenant_id,relation_id,document_id) DO UPDATE SET "
            "status='ACTIVE',excerpt=EXCLUDED.excerpt,excerpt_hash=EXCLUDED.excerpt_hash,"
            "chunk_id=EXCLUDED.chunk_id,extraction_run_id=EXCLUDED.extraction_run_id,"
            "page_start=EXCLUDED.page_start,page_end=EXCLUDED.page_end,"
            "confidence=EXCLUDED.confidence",
            (
                tenant_id, relation_id, document_id, chunk_id, extraction_run_id,
                excerpt, digest, page_start, page_end, confidence,
            ),
        )
    recompute_relation_status(db, tenant_id, relation_id)


def recompute_relation_status(
    db, tenant_id: str, relation_id: str, *, had_evidence: bool = False,
) -> str:
    """按证据集合重算关系状态。

    有有效证据 → ACTIVE；证据全部撤回 → RETRACTED；从未有证据的历史边保持
    ACTIVE，避免把无法追溯来源的既有数据直接隐藏。``had_evidence`` 用于
    文档删除后证据已被级联清空、但调用方知道它原本有来源的情况。
    """
    row = db.execute(
        "SELECT status FROM entity_relations WHERE tenant_id=? AND id=?",
        (tenant_id, relation_id),
    ).fetchone()
    if not row:
        return ""
    counts = db.execute(
        "SELECT COUNT(*) AS total, "
        "COUNT(*) FILTER (WHERE status='ACTIVE') AS active "
        "FROM entity_relation_evidence WHERE tenant_id=? AND relation_id=?",
        (tenant_id, relation_id),
    ).fetchone()
    total, active = int(counts["total"]), int(counts["active"])
    if active > 0:
        status = "ACTIVE"
    elif total > 0 or had_evidence:
        status = "RETRACTED"
    else:
        status = "ACTIVE"
    if status != row["status"]:
        db.execute(
            "UPDATE entity_relations SET status=?,version=version+1 WHERE tenant_id=? AND id=?",
            (status, tenant_id, relation_id),
        )
    return status


def related_entity_names(
    db,
    tenant_id: str,
    names: list[str],
    *,
    hops: int = 1,
    limit: int = 8,
) -> list[str]:
    """图谱扩展：与给定实体名有边相连的实体名（默认一跳，hops=2 走递归 CTE）。"""
    if not names or hops < 1:
        return []
    seeds = db.execute(
        "SELECT id FROM entities WHERE tenant_id=? AND name IN ({})".format(
            ",".join("?" for _ in names)
        ),
        (tenant_id, *names),
    ).fetchall()
    seed_ids = [str(row["id"]) for row in seeds]
    if not seed_ids:
        return []
    placeholders = ",".join("?" for _ in seed_ids)
    if hops == 1:
        rows = db.execute(
            "SELECT DISTINCT e.name FROM entity_relations r "
            "JOIN entities e ON e.id = CASE WHEN r.source_entity_id IN ({0}) "
            "THEN r.target_entity_id ELSE r.source_entity_id END "
            "WHERE r.tenant_id=? AND (r.source_entity_id IN ({0}) OR r.target_entity_id IN ({0})) "
            "AND e.tenant_id=? "
            "AND e.name NOT IN ({1}) LIMIT ?".format(placeholders, ",".join("?" for _ in names)),
            (*seed_ids, tenant_id, *seed_ids, *seed_ids, tenant_id, *names, limit),
        ).fetchall()
    else:
        rows = db.execute(
            "WITH RECURSIVE walk(id, depth) AS ( "
            # 逗号串而非 list 参数：数据库适配层会把 list 包成 Jsonb，无法转 uuid[]。
            "SELECT unnest(string_to_array(?, ',')::uuid[]), 0 "
            "UNION "
            "SELECT CASE WHEN r.source_entity_id=w.id THEN r.target_entity_id ELSE r.source_entity_id END, w.depth+1 "
            "FROM walk w JOIN entity_relations r ON r.tenant_id=? "
            "AND (r.source_entity_id=w.id OR r.target_entity_id=w.id) "
            "WHERE w.depth < ? "
            ") SELECT DISTINCT e.name FROM walk JOIN entities e ON e.id=walk.id "
            "WHERE e.tenant_id=? AND e.name NOT IN ({0}) LIMIT ?".format(",".join("?" for _ in names)),
            (",".join(seed_ids), tenant_id, hops, tenant_id, *names, limit),
        ).fetchall()
    return [str(row["name"]) for row in rows]


def multi_hop_neighbors(
    db,
    tenant_id: str,
    entity_id: str,
    *,
    hops: int = 2,
    limit: int = 20,
) -> list[dict]:
    """多跳邻居（无向）：返回 {entity_id, name, relation, depth}，按跳数升序。"""
    rows = db.execute(
        "WITH RECURSIVE walk(node, relation, depth) AS ( "
        "SELECT CASE WHEN r.source_entity_id=? THEN r.target_entity_id ELSE r.source_entity_id END, "
        "r.relation, 1 "
        "FROM entity_relations r WHERE r.tenant_id=? "
        "AND (r.source_entity_id=? OR r.target_entity_id=?) "
        "UNION "
        "SELECT CASE WHEN r.source_entity_id=w.node THEN r.target_entity_id ELSE r.source_entity_id END, "
        "r.relation, w.depth+1 "
        "FROM walk w JOIN entity_relations r ON r.tenant_id=? "
        "AND (r.source_entity_id=w.node OR r.target_entity_id=w.node) "
        "WHERE w.depth < ? "
        ") SELECT DISTINCT ON (w.node) w.node AS entity_id, e.name, w.relation, w.depth "
        "FROM walk w JOIN entities e ON e.id=w.node "
        "WHERE w.node<>? AND e.tenant_id=? ORDER BY w.node, w.depth LIMIT ?",
        (entity_id, tenant_id, entity_id, entity_id, tenant_id, hops, entity_id, tenant_id, limit),
    ).fetchall()
    return [
        {
            "entity_id": str(row["entity_id"]),
            "name": str(row["name"]),
            "relation": str(row["relation"]),
            "depth": int(row["depth"]),
        }
        for row in rows
    ]


def discover_alias_pairs(db, tenant_id: str, *, limit: int = 20) -> list[dict]:
    """自动别名发现：规范化后互相包含的实体名对，供人工确认。

    只报告尚未登记为别名、且两个名字都 ≥ ``MIN_ALIAS_LENGTH`` 的对；
    短名是长名的规范化子串时，短名候选作为长名实体的别名。
    """
    rows = db.execute(
        "SELECT id,name FROM entities WHERE tenant_id=? AND entity_type='term' "
        "AND status='ACTIVE' ORDER BY length(name) DESC LIMIT 200",
        (tenant_id,),
    ).fetchall()
    entities = [(str(row["id"]), str(row["name"])) for row in rows]
    known = {
        str(row["alias"])
        for row in db.execute(
            "SELECT alias FROM entity_aliases WHERE tenant_id=?", (tenant_id,)
        ).fetchall()
    }
    pairs: list[dict] = []
    normalized_cache = {entity_id: normalize_name(name) for entity_id, name in entities}
    for index, (long_id, long_name) in enumerate(entities):
        long_norm = normalized_cache[long_id]
        if len(long_norm) < MIN_ALIAS_LENGTH:
            continue
        for short_id, short_name in entities[index + 1:]:
            short_norm = normalized_cache[short_id]
            if len(short_norm) < MIN_ALIAS_LENGTH or short_norm == long_norm:
                continue
            if short_name in known or short_norm in known:
                continue
            if short_norm in long_norm:
                pairs.append({
                    "alias": short_name,
                    "alias_entity_id": short_id,
                    "entity_id": long_id,
                    "entity_name": long_name,
                })
                if len(pairs) >= limit:
                    return pairs
    return pairs

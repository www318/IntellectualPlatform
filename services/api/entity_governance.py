"""KG-03 实体治理：软合并、撤销合并与合并候选队列。

设计约束：

* **软合并**。source 实体不删除，只置为 ``MERGED`` 并写入 ``merged_into_id``；
  事实、关系、别名与文档来源迁移到 target。撤销合并按事件快照回滚。
* **可追溯**。每次合并/撤销写 ``kg_entity_merge_events``（完整快照）与
  ``kg_governance_audit``（治理时间线），不覆盖历史。
* **确定性消歧**。候选只来自规范化包含关系，不做模糊自动合并；批准前必须
  由管理员确认。
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from packages.context_model.names import normalize_name

from services.api.entity_acl import entity_source_document_ids
from services.api.entity_resolution import (
    discover_alias_pairs,
    recompute_relation_status,
)


def _uuid(value: Any, name: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be a UUID") from error


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _decode_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _audit(
    db,
    tenant_id: str,
    action: str,
    target_type: str,
    target_id: str,
    actor_id: str | None,
    before: dict,
    after: dict,
    reason: str = "",
) -> None:
    db.execute(
        "INSERT INTO kg_governance_audit"
        "(id,tenant_id,action,target_type,target_id,actor_id,before_json,after_json,reason) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()), tenant_id, action, target_type, target_id, actor_id,
            json.dumps(before, ensure_ascii=False, default=_jsonable),
            json.dumps(after, ensure_ascii=False, default=_jsonable),
            reason,
        ),
    )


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


def _relation_evidence(db, tenant_id: str, relation_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT id,document_id,source_type,source_id,source_version,chunk_id,extraction_run_id,"
        "excerpt,excerpt_hash,page_start,page_end,confidence,status,created_at "
        "FROM entity_relation_evidence WHERE tenant_id=? AND relation_id=?",
        (tenant_id, relation_id),
    ).fetchall()
    return [
        {key: _jsonable(row[key]) for key in row.keys()}
        for row in rows
    ]


def _move_relations(
    db, tenant_id: str, target_id: str, source_id: str,
) -> list[dict[str, Any]]:
    """把指向 source 的关系改指 target；冲突边去重并记录快照供撤销恢复。"""
    rows = db.execute(
        "SELECT id,source_entity_id,target_entity_id,relation,document_id,weight,status,"
        "confidence,properties,ontology_version,version,valid_from,valid_to,tx_from "
        "FROM entity_relations WHERE tenant_id=? "
        "AND (source_entity_id=? OR target_entity_id=?)",
        (tenant_id, source_id, source_id),
    ).fetchall()
    changes: list[dict[str, Any]] = []
    for row in rows:
        row = dict(row)
        original_source = str(row["source_entity_id"])
        original_target = str(row["target_entity_id"])
        new_source = target_id if original_source == source_id else original_source
        new_target = target_id if original_target == source_id else original_target
        snapshot = {
            "id": str(row["id"]),
            "source_entity_id": original_source,
            "target_entity_id": original_target,
            "relation": row["relation"],
            "document_id": _jsonable(row["document_id"]),
            "weight": row["weight"],
            "status": row["status"],
            "confidence": row["confidence"],
            "properties": _decode_json(row["properties"]),
            "ontology_version": row["ontology_version"],
            "valid_from": _jsonable(row["valid_from"]),
            "valid_to": _jsonable(row["valid_to"]),
            "tx_from": _jsonable(row["tx_from"]),
        }
        if new_source == new_target:
            # source→target 这类边合并后成为自环，删除并由快照支持撤销。
            evidence = _relation_evidence(db, tenant_id, str(row["id"]))
            db.execute("DELETE FROM entity_relations WHERE tenant_id=? AND id=?", (tenant_id, row["id"]))
            changes.append({"action": "deleted_loop", "row": snapshot, "evidence": evidence})
            continue
        conflict = db.execute(
            "SELECT id FROM entity_relations WHERE tenant_id=? AND source_entity_id=? "
            "AND target_entity_id=? AND relation=? AND id<>?",
            (tenant_id, new_source, new_target, row["relation"], row["id"]),
        ).fetchone()
        if conflict:
            # 合并后与已有边同键：保留已有边，把证据迁过去再删除重复边。
            conflict_id = str(conflict["id"])
            evidence = _relation_evidence(db, tenant_id, str(row["id"]))
            moved_ids = []
            for item in evidence:
                moved = db.execute(
                    "UPDATE entity_relation_evidence SET relation_id=? "
                    "WHERE tenant_id=? AND id=?",
                    (conflict_id, tenant_id, item["id"]),
                ).rowcount
                if moved:
                    moved_ids.append(item["id"])
            db.execute("DELETE FROM entity_relations WHERE tenant_id=? AND id=?", (tenant_id, row["id"]))
            changes.append({
                "action": "deleted_duplicate",
                "row": snapshot,
                "evidence": evidence,
                "moved_evidence_ids": moved_ids,
            })
            continue
        db.execute(
            "UPDATE entity_relations SET source_entity_id=?,target_entity_id=?,"
            "version=version+1 WHERE tenant_id=? AND id=?",
            (new_source, new_target, tenant_id, row["id"]),
        )
        changes.append({
            "action": "updated",
            "id": str(row["id"]),
            "source_before": original_source,
            "target_before": original_target,
        })
    return changes


def merge_entities(
    db,
    tenant_id: str,
    target_id: str,
    source_id: str,
    *,
    actor_id: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """把 source 软合并进 target，并写合并事件与治理审计。"""
    target_id = _uuid(target_id, "target_entity_id")
    source_id = _uuid(source_id, "source_entity_id")
    if target_id == source_id:
        raise ValueError("cannot merge an entity into itself")

    rows = db.execute(
        "SELECT id,name,entity_type,status,merged_into_id,description,properties,"
        "ontology_version,version FROM entities WHERE tenant_id=? AND id IN (?,?)",
        (tenant_id, target_id, source_id),
    ).fetchall()
    if len(rows) != 2:
        raise LookupError("both entities must exist in this tenant")
    info = {str(row["id"]): dict(row) for row in rows}
    source, target = info[source_id], info[target_id]
    if source["status"] == "MERGED":
        raise ValueError("source entity is already merged")
    if target["status"] == "MERGED":
        raise ValueError("target entity is merged; merge into its canonical entity instead")

    source_documents = entity_source_document_ids(db, tenant_id, source_id)

    subject_facts = [
        str(row["id"]) for row in db.execute(
            "SELECT id FROM facts WHERE tenant_id=? AND subject_entity_id=?",
            (tenant_id, source_id),
        ).fetchall()
    ]
    object_facts = [
        str(row["id"]) for row in db.execute(
            "SELECT id FROM facts WHERE tenant_id=? AND object_entity_id=?",
            (tenant_id, source_id),
        ).fetchall()
    ]
    db.execute(
        "UPDATE facts SET subject_entity_id=? WHERE tenant_id=? AND subject_entity_id=?",
        (target_id, tenant_id, source_id),
    )
    db.execute(
        "UPDATE facts SET object_entity_id=? WHERE tenant_id=? AND object_entity_id=?",
        (target_id, tenant_id, source_id),
    )

    relations = _move_relations(db, tenant_id, target_id, source_id)

    target_links = {
        str(row["document_id"]): float(row["weight"]) for row in db.execute(
            "SELECT document_id,weight FROM document_entities WHERE tenant_id=? AND entity_id=?",
            (tenant_id, target_id),
        ).fetchall()
    }
    documents = [
        {
            "document_id": str(row["document_id"]),
            "weight": float(row["weight"]),
            "target_had_link": str(row["document_id"]) in target_links,
        }
        for row in db.execute(
            "SELECT document_id,weight FROM document_entities WHERE tenant_id=? AND entity_id=?",
            (tenant_id, source_id),
        ).fetchall()
    ]
    db.execute(
        "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) "
        "SELECT tenant_id,document_id,?,weight FROM document_entities WHERE tenant_id=? AND entity_id=? "
        "ON CONFLICT (document_id, entity_id) DO UPDATE "
        "SET weight=GREATEST(document_entities.weight, EXCLUDED.weight)",
        (target_id, tenant_id, source_id),
    )
    db.execute("DELETE FROM document_entities WHERE tenant_id=? AND entity_id=?", (tenant_id, source_id))

    aliases: list[dict[str, Any]] = []
    for row in db.execute(
        "SELECT alias,status FROM entity_aliases WHERE tenant_id=? AND entity_id=?",
        (tenant_id, source_id),
    ).fetchall():
        # 已拒绝的别名不随合并迁移：它们本来就不该指向新实体。
        if row["status"] == "REJECTED":
            continue
        db.execute(
            "UPDATE entity_aliases SET entity_id=? WHERE tenant_id=? AND alias=?",
            (target_id, tenant_id, row["alias"]),
        )
        aliases.append({"alias": row["alias"], "previous_status": row["status"]})

    name_alias: dict[str, Any] | None = None
    existing = db.execute(
        "SELECT entity_id FROM entity_aliases WHERE tenant_id=? AND alias=?",
        (tenant_id, source["name"]),
    ).fetchone()
    prior_entity_id = str(existing["entity_id"]) if existing else None
    if prior_entity_id in (None, source_id, target_id):
        created = prior_entity_id != target_id
        db.execute(
            "INSERT INTO entity_aliases(tenant_id,alias,entity_id,normalized_alias,source,status) "
            "VALUES(?,?,?,?,'merge','APPROVED') "
            "ON CONFLICT (tenant_id,alias) DO UPDATE SET entity_id=EXCLUDED.entity_id,"
            "normalized_alias=EXCLUDED.normalized_alias",
            (tenant_id, source["name"], target_id, normalize_name(source["name"])),
        )
        for document_id in source_documents:
            db.execute(
                "INSERT INTO entity_alias_evidence(tenant_id,alias,document_id) VALUES(?,?,?) "
                "ON CONFLICT DO NOTHING",
                (tenant_id, source["name"], document_id),
            )
        if created:
            name_alias = {"alias": source["name"], "prior_entity_id": prior_entity_id}

    db.execute(
        "UPDATE entities SET status='MERGED',merged_into_id=?,version=version+1,updated_at=now() "
        "WHERE tenant_id=? AND id=?",
        (target_id, tenant_id, source_id),
    )

    payload = {
        "source": {
            "id": source_id,
            "name": source["name"],
            "entity_type": source["entity_type"],
            "description": source["description"],
            "properties": _decode_json(source["properties"]),
            "ontology_version": source["ontology_version"],
            "version": source["version"],
        },
        "facts": {"subject": subject_facts, "object": object_facts},
        "relations": relations,
        "documents": documents,
        "aliases": aliases,
        "name_alias": name_alias,
    }
    event_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO kg_entity_merge_events"
        "(id,tenant_id,action,target_entity_id,source_entity_id,actor_id,reason,payload_json) "
        "VALUES(?,?,'MERGE',?,?,?,?,?)",
        (
            event_id, tenant_id, target_id, source_id, actor_id, reason,
            json.dumps(payload, ensure_ascii=False, default=_jsonable),
        ),
    )
    _audit(
        db, tenant_id, "entity.merge", "entity", target_id, actor_id,
        {"source": source_id, "name": source["name"]}, {"merge_event_id": event_id}, reason,
    )
    _reconcile_responsibility(db, tenant_id)
    db.commit()
    return {
        "merge_event_id": event_id,
        "facts_repointed": len(subject_facts) + len(object_facts),
        "relations_changed": len(relations),
        "aliases_moved": len(aliases),
        "documents_moved": len(documents),
    }


def _restore_relations(db, tenant_id: str, changes: list[dict[str, Any]]) -> int:
    restored = 0
    for change in reversed(changes):
        action = change.get("action")
        if action == "updated":
            db.execute(
                "UPDATE entity_relations SET source_entity_id=?,target_entity_id=?,"
                "version=version+1 WHERE tenant_id=? AND id=?",
                (change["source_before"], change["target_before"], tenant_id, change["id"]),
            )
            restored += 1
            continue
        row = change.get("row") or {}
        if not row:
            continue
        conflict = db.execute(
            "SELECT 1 FROM entity_relations WHERE tenant_id=? AND source_entity_id=? "
            "AND target_entity_id=? AND relation=?",
            (tenant_id, row["source_entity_id"], row["target_entity_id"], row["relation"]),
        ).fetchone()
        if conflict:
            # 合并后的边仍然存在（例如撤销前又新增了同一关系），不强行恢复旧边。
            continue
        db.execute(
            "INSERT INTO entity_relations"
            "(id,tenant_id,source_entity_id,target_entity_id,relation,document_id,weight,status,"
            "confidence,properties,ontology_version,version,valid_from,valid_to,tx_from) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,1,?,?,?) ON CONFLICT DO NOTHING",
            (
                row["id"], tenant_id, row["source_entity_id"], row["target_entity_id"],
                row["relation"], row.get("document_id"), row.get("weight", 1.0),
                row.get("status", "ACTIVE"), row.get("confidence", 1.0),
                json.dumps(row.get("properties") or {}, ensure_ascii=False),
                row.get("ontology_version", 1), row.get("valid_from"), row.get("valid_to"),
                row.get("tx_from"),
            ),
        )
        moved_ids = set(change.get("moved_evidence_ids") or [])
        for evidence in change.get("evidence") or []:
            if evidence["id"] in moved_ids:
                db.execute(
                    "UPDATE entity_relation_evidence SET relation_id=? "
                    "WHERE tenant_id=? AND id=?",
                    (row["id"], tenant_id, evidence["id"]),
                )
                continue
            db.execute(
                "INSERT INTO entity_relation_evidence"
                "(id,tenant_id,relation_id,document_id,source_type,source_id,source_version,"
                "chunk_id,extraction_run_id,excerpt,excerpt_hash,page_start,page_end,"
                "confidence,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                (
                    evidence["id"], tenant_id, row["id"], evidence["document_id"],
                    evidence.get("source_type", "document"), evidence.get("source_id"),
                    evidence.get("source_version"), evidence.get("chunk_id"),
                    evidence.get("extraction_run_id"), evidence.get("excerpt", ""),
                    evidence.get("excerpt_hash", ""), evidence.get("page_start"),
                    evidence.get("page_end"), evidence.get("confidence", 1.0),
                    evidence.get("status", "ACTIVE"), evidence.get("created_at"),
                ),
            )
        restored += 1
        recompute_relation_status(db, tenant_id, row["id"])
    return restored


def undo_merge(
    db,
    tenant_id: str,
    merge_event_id: str,
    *,
    actor_id: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """按合并事件快照撤销一次合并。"""
    merge_event_id = _uuid(merge_event_id, "merge_event_id")
    event = db.execute(
        "SELECT id,target_entity_id,source_entity_id,payload_json,undone_at "
        "FROM kg_entity_merge_events WHERE tenant_id=? AND id=? AND action='MERGE'",
        (tenant_id, merge_event_id),
    ).fetchone()
    if not event:
        raise LookupError("merge event not found")
    if event["undone_at"] is not None:
        raise ValueError("merge event has already been undone")
    payload = _decode_json(event["payload_json"])
    if not isinstance(payload, dict):
        raise ValueError("merge event payload is unreadable")

    target_id = str(event["target_entity_id"])
    source_id = str(event["source_entity_id"])
    source = db.execute(
        "SELECT id,status,merged_into_id FROM entities WHERE tenant_id=? AND id=?",
        (tenant_id, source_id),
    ).fetchone()
    if not source:
        raise LookupError("source entity no longer exists")
    if source["status"] != "MERGED" or str(source["merged_into_id"] or "") != target_id:
        raise ValueError("source entity is not currently merged into this target")

    facts = payload.get("facts") or {}
    for fact_id in facts.get("subject") or []:
        db.execute(
            "UPDATE facts SET subject_entity_id=? WHERE tenant_id=? AND id=? AND subject_entity_id=?",
            (source_id, tenant_id, fact_id, target_id),
        )
    for fact_id in facts.get("object") or []:
        db.execute(
            "UPDATE facts SET object_entity_id=? WHERE tenant_id=? AND id=? AND object_entity_id=?",
            (source_id, tenant_id, fact_id, target_id),
        )

    restored_relations = _restore_relations(db, tenant_id, payload.get("relations") or [])

    for document in payload.get("documents") or []:
        db.execute(
            "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) VALUES(?,?,?,?) "
            "ON CONFLICT (document_id, entity_id) DO UPDATE SET weight=EXCLUDED.weight",
            (tenant_id, document["document_id"], source_id, document.get("weight", 1.0)),
        )
        if not document.get("target_had_link"):
            db.execute(
                "DELETE FROM document_entities WHERE tenant_id=? AND document_id=? AND entity_id=?",
                (tenant_id, document["document_id"], target_id),
            )

    for alias in payload.get("aliases") or []:
        db.execute(
            "UPDATE entity_aliases SET entity_id=? WHERE tenant_id=? AND alias=? AND entity_id=?",
            (source_id, tenant_id, alias["alias"], target_id),
        )
    name_alias = payload.get("name_alias")
    if name_alias:
        current = db.execute(
            "SELECT entity_id FROM entity_aliases WHERE tenant_id=? AND alias=?",
            (tenant_id, name_alias["alias"]),
        ).fetchone()
        if current and str(current["entity_id"]) == target_id:
            if name_alias.get("prior_entity_id"):
                db.execute(
                    "UPDATE entity_aliases SET entity_id=? WHERE tenant_id=? AND alias=?",
                    (name_alias["prior_entity_id"], tenant_id, name_alias["alias"]),
                )
            else:
                db.execute(
                    "DELETE FROM entity_aliases WHERE tenant_id=? AND alias=?",
                    (tenant_id, name_alias["alias"]),
                )

    db.execute(
        "UPDATE entities SET status='ACTIVE',merged_into_id=NULL,version=version+1,updated_at=now() "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, source_id),
    )
    db.execute(
        "UPDATE kg_entity_merge_events SET undone_at=now() WHERE tenant_id=? AND id=?",
        (tenant_id, merge_event_id),
    )
    undo_event_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO kg_entity_merge_events"
        "(id,tenant_id,action,target_entity_id,source_entity_id,merge_event_id,actor_id,reason,payload_json) "
        "VALUES(?,?,'UNDO',?,?,?,?,?,'{}'::jsonb)",
        (undo_event_id, tenant_id, target_id, source_id, merge_event_id, actor_id, reason),
    )
    _audit(
        db, tenant_id, "entity.merge.undo", "entity", source_id, actor_id,
        {"merge_event_id": merge_event_id}, {"undo_event_id": undo_event_id}, reason,
    )
    _reconcile_responsibility(db, tenant_id)
    db.commit()
    return {
        "merge_event_id": merge_event_id,
        "undo_event_id": undo_event_id,
        "source_entity_id": source_id,
        "target_entity_id": target_id,
        "relations_restored": restored_relations,
    }


def refresh_merge_candidates(
    db, tenant_id: str, *, limit: int = 50, created_by: str | None = None,
) -> list[dict[str, Any]]:
    """从规范化包含关系生成候选；已拒绝的候选重新出现时回到待审。"""
    for pair in discover_alias_pairs(db, tenant_id, limit=limit):
        source = normalize_name(pair["alias"])
        target = normalize_name(pair["entity_name"])
        score = min(1.0, len(source) / len(target)) if target else 0.0
        db.execute(
            "INSERT INTO kg_entity_merge_candidates"
            "(id,tenant_id,source_entity_id,target_entity_id,score,reason,created_by) "
            "VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT (tenant_id,source_entity_id,target_entity_id) DO UPDATE "
            "SET score=EXCLUDED.score,reason=EXCLUDED.reason,"
            "status=CASE WHEN kg_entity_merge_candidates.status='REJECTED' "
            "THEN 'PENDING' ELSE kg_entity_merge_candidates.status END",
            (
                str(uuid.uuid4()), tenant_id, pair["alias_entity_id"], pair["entity_id"],
                score, "normalized containment", created_by,
            ),
        )
    db.commit()
    return list_merge_candidates(db, tenant_id, status="PENDING", limit=limit)


def list_merge_candidates(
    db, tenant_id: str, *, status: str = "PENDING", limit: int = 50,
) -> list[dict[str, Any]]:
    clauses = ["c.tenant_id=?"]
    params: list[Any] = [tenant_id]
    if status:
        clauses.append("c.status=?")
        params.append(status)
    rows = db.execute(
        "SELECT c.id,c.source_entity_id,c.target_entity_id,c.score,c.reason,c.status,"
        "c.created_at,s.name AS source_name,t.name AS target_name "
        "FROM kg_entity_merge_candidates c "
        "JOIN entities s ON s.tenant_id=c.tenant_id AND s.id=c.source_entity_id "
        "JOIN entities t ON t.tenant_id=c.tenant_id AND t.id=c.target_entity_id "
        "WHERE " + " AND ".join(clauses) + " "
        "ORDER BY c.score DESC, c.created_at DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "source_entity_id": str(row["source_entity_id"]),
            "target_entity_id": str(row["target_entity_id"]),
            "source_name": row["source_name"],
            "target_name": row["target_name"],
            "score": float(row["score"]),
            "reason": row["reason"],
            "status": row["status"],
            "created_at": _jsonable(row["created_at"]),
        }
        for row in rows
    ]


def decide_merge_candidate(
    db,
    tenant_id: str,
    candidate_id: str,
    *,
    approve: bool,
    actor_id: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """批准即执行软合并；拒绝只改状态，保留候选供后续追溯。"""
    candidate_id = _uuid(candidate_id, "candidate_id")
    candidate = db.execute(
        "SELECT id,source_entity_id,target_entity_id,status FROM kg_entity_merge_candidates "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, candidate_id),
    ).fetchone()
    if not candidate:
        raise LookupError("merge candidate not found")
    if candidate["status"] != "PENDING":
        raise ValueError("merge candidate has already been decided")

    result: dict[str, Any] = {}
    if approve:
        result = merge_entities(
            db, tenant_id, str(candidate["target_entity_id"]), str(candidate["source_entity_id"]),
            actor_id=actor_id, reason=reason,
        )
        status = "APPROVED"
    else:
        status = "REJECTED"

    db.execute(
        "UPDATE kg_entity_merge_candidates SET status=?,decided_by=?,decided_at=now() "
        "WHERE tenant_id=? AND id=? AND status='PENDING'",
        (status, actor_id, tenant_id, candidate_id),
    )
    _audit(
        db, tenant_id, f"entity.merge_candidate.{'approve' if approve else 'reject'}",
        "kg_entity_merge_candidate", candidate_id, actor_id, {"status": "PENDING"},
        {"status": status, **result}, reason,
    )
    db.commit()
    return {"candidate_id": candidate_id, "status": status, **result}


def list_merge_events(
    db, tenant_id: str, *, source_entity_id: str | None = None, limit: int = 50,
) -> list[dict[str, Any]]:
    clauses = ["e.tenant_id=?"]
    params: list[Any] = [tenant_id]
    if source_entity_id:
        clauses.append("e.source_entity_id=?")
        params.append(_uuid(source_entity_id, "source_entity_id"))
    rows = db.execute(
        "SELECT e.id,e.action,e.source_entity_id,e.target_entity_id,e.merge_event_id,"
        "e.actor_id,e.reason,e.undone_at,e.created_at,s.name AS source_name,t.name AS target_name "
        "FROM kg_entity_merge_events e "
        "JOIN entities s ON s.tenant_id=e.tenant_id AND s.id=e.source_entity_id "
        "JOIN entities t ON t.tenant_id=e.tenant_id AND t.id=e.target_entity_id "
        "WHERE " + " AND ".join(clauses) + " ORDER BY e.created_at DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "action": row["action"],
            "source_entity_id": str(row["source_entity_id"]),
            "target_entity_id": str(row["target_entity_id"]),
            "source_name": row["source_name"],
            "target_name": row["target_name"],
            "merge_event_id": str(row["merge_event_id"]) if row["merge_event_id"] else None,
            "actor_id": str(row["actor_id"]) if row["actor_id"] else None,
            "reason": row["reason"],
            "undone_at": _jsonable(row["undone_at"]),
            "created_at": _jsonable(row["created_at"]),
        }
        for row in rows
    ]


__all__ = [
    "add_entity_alias",
    "decide_merge_candidate",
    "list_entity_aliases",
    "list_merge_candidates",
    "list_merge_events",
    "merge_entities",
    "refresh_merge_candidates",
    "remove_entity_alias",
    "review_relation_evidence",
    "undo_merge",
]


# ---------------------------------------------------------------- 别名与关系审核


def list_entity_aliases(
    db, tenant_id: str, entity_id: str,
) -> list[dict[str, Any]]:
    """管理员视角：实体别名及其来源文档；不应用于普通用户响应。"""
    entity_id = _uuid(entity_id, "entity_id")
    rows = db.execute(
        "SELECT alias,normalized_alias,status,source,confidence,updated_at "
        "FROM entity_aliases WHERE tenant_id=? AND entity_id=? ORDER BY alias",
        (tenant_id, entity_id),
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        documents = db.execute(
            "SELECT d.id,d.filename FROM entity_alias_evidence e "
            "JOIN documents d ON d.tenant_id=e.tenant_id AND d.id=e.document_id "
            "WHERE e.tenant_id=? AND e.alias=? ORDER BY d.filename",
            (tenant_id, row["alias"]),
        ).fetchall()
        result.append({
            "alias": row["alias"],
            "normalized_alias": row["normalized_alias"],
            "status": row["status"],
            "source": row["source"],
            "confidence": float(row["confidence"]),
            "documents": [
                {"document_id": str(item["id"]), "filename": item["filename"]}
                for item in documents
            ],
            "updated_at": _jsonable(row["updated_at"]),
        })
    return result


def add_entity_alias(
    db,
    tenant_id: str,
    entity_id: str,
    alias: str,
    *,
    source_document_id: str | None = None,
    actor_id: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """给实体追加别名；带来源文档时同时登记证据，保证 ACL 可追溯。"""
    from services.api.context_facts import add_alias

    entity_id = _uuid(entity_id, "entity_id")
    alias = (alias or "").strip()
    if not alias:
        raise ValueError("alias is required")
    document_id = _uuid(source_document_id, "source_document_id") if source_document_id else None
    add_alias(db, tenant_id, entity_id, alias, source_document_id=document_id)
    _audit(
        db, tenant_id, "knowledge_graph.entity.alias.add", "entity", entity_id,
        actor_id, {}, {"alias": alias, "source_document_id": document_id}, reason,
    )
    db.commit()
    return {"entity_id": entity_id, "alias": alias, "source_document_id": document_id}


def remove_entity_alias(
    db,
    tenant_id: str,
    entity_id: str,
    alias: str,
    *,
    actor_id: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """只允许移除指向该实体的别名；证据随别名级联删除。"""
    entity_id = _uuid(entity_id, "entity_id")
    alias = (alias or "").strip()
    row = db.execute(
        "SELECT alias,status,source FROM entity_aliases "
        "WHERE tenant_id=? AND entity_id=? AND alias=?",
        (tenant_id, entity_id, alias),
    ).fetchone()
    if row is None:
        raise LookupError("alias not found for entity")
    db.execute(
        "DELETE FROM entity_aliases WHERE tenant_id=? AND entity_id=? AND alias=?",
        (tenant_id, entity_id, alias),
    )
    _audit(
        db, tenant_id, "knowledge_graph.entity.alias.remove", "entity", entity_id,
        actor_id, {"alias": alias, "status": row["status"], "source": row["source"]}, {}, reason,
    )
    db.commit()
    return {"entity_id": entity_id, "alias": alias, "removed": True}


def review_relation_evidence(
    db,
    tenant_id: str,
    relationship_id: str,
    evidence_id: str,
    *,
    action: str,
    actor_id: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """审核一条关系证据：通过恢复 ACTIVE，撤回置为 RETRACTED 并重算关系状态。"""
    relationship_id = _uuid(relationship_id, "relationship_id")
    evidence_id = _uuid(evidence_id, "evidence_id")
    if action not in ("approve", "retract"):
        raise ValueError("action must be approve or retract")
    row = db.execute(
        "SELECT id,status FROM entity_relation_evidence "
        "WHERE tenant_id=? AND relation_id=? AND id=?",
        (tenant_id, relationship_id, evidence_id),
    ).fetchone()
    if row is None:
        raise LookupError("evidence not found for relationship")
    status = "ACTIVE" if action == "approve" else "RETRACTED"
    db.execute(
        "UPDATE entity_relation_evidence SET status=? "
        "WHERE tenant_id=? AND relation_id=? AND id=?",
        (status, tenant_id, relationship_id, evidence_id),
    )
    relationship_status = recompute_relation_status(db, tenant_id, relationship_id)
    _audit(
        db, tenant_id, "knowledge_graph.relationship.evidence.review",
        "entity_relation", relationship_id, actor_id,
        {"evidence_id": evidence_id, "status": row["status"]},
        {"evidence_id": evidence_id, "status": status,
         "relationship_status": relationship_status},
        reason,
    )
    db.commit()
    return {
        "relationship_id": relationship_id,
        "evidence_id": evidence_id,
        "evidence_status": status,
        "relationship_status": relationship_status,
    }

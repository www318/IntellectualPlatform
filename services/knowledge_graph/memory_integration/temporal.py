"""KG-13-04 统一时间查询服务（适配层，不新建历史存储）。

* Memory 与 Graph 使用同一套区间语义：``[from, to)``。
* ACL 在返回前执行：Memory 只返回调用者自己的；Fact 要求**全部**证据文档可见；
  Relation 走 ``graph_acl``。合并发生在 ACL 之后，不依赖前端过滤。
* 关系行只是当前投影（``history_complete=False``），历史以 ``facts`` 为准。
"""
from __future__ import annotations

import uuid
from typing import Any

from services.api import graph_acl
from services.api.document_acl import visible_document_ids
from services.knowledge_graph.memory_integration import (
    repository,
    temporal_policy,
    temporal_repository,
)
from services.knowledge_graph.memory_integration.errors import (
    EntityUnavailableError,
    ProvenanceAccessDeniedError,
    ProvenanceError,
)
from services.knowledge_graph.memory_integration.temporal_models import (
    TemporalItem,
    TemporalQuery,
)


def _uuid(value: Any, field: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as error:
        raise ProvenanceError(f"{field} must be a UUID") from error


class TemporalQueryService:
    """统一时间视图：query_knowledge_at / 历史 / 版本比较。"""

    # ---------------------------------------------------------------- 适配
    def _memory_items(self, rows: list[dict]) -> list[TemporalItem]:
        return [
            TemporalItem(
                kind="memory",
                id=str(row["id"]),
                status=row["status"],
                content=row["content"],
                confidence=float(row["confidence"]),
                owner_id=str(row["user_id"]),
                valid_from=row["valid_from"],
                valid_to=row["valid_to"],
                tx_from=row["tx_from"],
                tx_to=row["tx_to"],
                superseded_by=str(row["superseded_by"]) if row["superseded_by"] else None,
                access_scope="owner",
                temporal_source="memory_row",
                history_complete=True,
            )
            for row in rows
        ]

    def _fact_items(
        self, db, tenant_id: str, rows: list[dict], *, user_id: str | None, admin: bool,
    ) -> list[TemporalItem]:
        if not rows:
            return []
        evidence = temporal_repository.fact_evidence_documents(
            db, tenant_id, [str(row["id"]) for row in rows],
        )
        if admin:
            visible: set[str] = {doc for docs in evidence.values() for doc in docs}
        else:
            try:
                visible = visible_document_ids(
                    db, tenant_id, user_id,
                    {doc for docs in evidence.values() for doc in docs},
                )
            except Exception:
                return []
        entity_ids = {
            str(row[key]) for row in rows
            for key in ("subject_entity_id", "object_entity_id") if row.get(key)
        }
        names = repository.entity_briefs(db, tenant_id, entity_ids)
        documents = self._document_names(
            db, tenant_id, {doc for docs in evidence.values() for doc in docs},
        )
        items: list[TemporalItem] = []
        for row in rows:
            fact_id = str(row["id"])
            docs = evidence.get(fact_id) or []
            if not docs or any(doc not in visible for doc in docs):
                continue
            subject = names.get(str(row["subject_entity_id"]), {}).get("name", "")
            object_id = str(row["object_entity_id"]) if row.get("object_entity_id") else None
            object_name = (
                names.get(object_id, {}).get("name", "") if object_id else row["object_literal"]
            )
            items.append(TemporalItem(
                kind="fact",
                id=fact_id,
                status=row["status"],
                content=f"{subject} --{row['predicate']}--> {object_name}",
                subject_id=str(row["subject_entity_id"]),
                object_id=object_id,
                predicate=row["predicate"],
                confidence=float(row["confidence"]),
                valid_from=row["valid_from"],
                valid_to=row["valid_to"],
                tx_from=row["tx_from"],
                tx_to=row["tx_to"],
                access_scope="document_acl",
                temporal_source="fact_row",
                history_complete=True,
                citations=tuple(
                    {"document_id": doc, "filename": documents.get(doc, "")} for doc in docs
                ),
            ))
        return items

    def _document_names(self, db, tenant_id: str, document_ids: set[str]) -> dict[str, str]:
        if not document_ids:
            return {}
        rows = db.execute(
            "SELECT id,filename FROM documents WHERE tenant_id=? "
            "AND id = ANY(string_to_array(?, ',')::uuid[])",
            (tenant_id, ",".join(sorted(document_ids))),
        ).fetchall()
        return {str(row["id"]): row["filename"] for row in rows}

    def _relation_items(
        self, db, tenant_id: str, rows: list[dict], *, user_id: str | None, admin: bool,
    ) -> list[TemporalItem]:
        if not rows:
            return []
        visible = graph_acl.filter_visible_edges(
            db, tenant_id, user_id, [str(row["id"]) for row in rows], admin=admin,
        )
        return [
            TemporalItem(
                kind="relation",
                id=str(row["id"]),
                status=row["status"],
                subject_id=str(row["source_entity_id"]),
                object_id=str(row["target_entity_id"]),
                predicate=row["relation"],
                confidence=float(row["confidence"]),
                valid_from=row["valid_from"],
                valid_to=row["valid_to"],
                tx_from=row["tx_from"],
                tx_to=row["tx_to"],
                access_scope="graph_acl",
                temporal_source="relation_projection",
                history_complete=False,
            )
            for row in rows if str(row["id"]) in visible
        ]

    def _linked_memory_ids(self, db, tenant_id: str, entity_id: str) -> list[str]:
        rows, _ = repository.list_links(
            db, tenant_id, entity_id=entity_id, limit=200, offset=0,
        )
        return [row["memory_id"] for row in rows if row["status"] in ("PENDING", "CONFIRMED")]

    # ---------------------------------------------------------------- 查询
    def query_knowledge_at(
        self,
        db,
        tenant_id: str,
        *,
        valid_at=None,
        known_at=None,
        entity_id: str | None = None,
        user_id: str | None = None,
        admin: bool = False,
        limit: int = 50,
    ) -> dict[str, Any]:
        """在 ``valid_at``（现实）与 ``known_at``（系统认知）两个时间点上取统一视图。"""
        valid_at = temporal_policy.ensure_aware(valid_at, "valid_at")
        known_at = temporal_policy.ensure_aware(known_at, "known_at")
        entity_uuid = _uuid(entity_id, "entity_id") if entity_id else None
        if entity_uuid and not graph_acl.can_read_entity(
            db, tenant_id, user_id, entity_uuid, admin=admin,
        ):
            raise EntityUnavailableError("entity not found")

        memory_ids = (
            self._linked_memory_ids(db, tenant_id, entity_uuid) if entity_uuid else None
        )
        memories = temporal_repository.memory_rows(
            db, tenant_id, user_id=str(user_id or ""), memory_ids=memory_ids,
            valid_at=valid_at, known_at=known_at, limit=limit,
        )
        facts = temporal_repository.fact_rows(
            db, tenant_id, entity_id=entity_uuid, valid_at=valid_at, known_at=known_at,
            limit=limit,
        )
        relations = (
            temporal_repository.relation_rows(db, tenant_id, entity_uuid, limit=limit)
            if entity_uuid else []
        )
        items = (
            self._fact_items(db, tenant_id, facts, user_id=user_id, admin=admin)
            + self._memory_items(memories)
            + self._relation_items(db, tenant_id, relations, user_id=user_id, admin=admin)
        )
        items = [item for item in items if temporal_policy.is_effective(item.status)]
        items.sort(key=lambda item: (item.valid_from is None, item.valid_from), reverse=True)
        return {
            "query": TemporalQuery(valid_at, known_at, entity_uuid).as_dict(),
            "semantics": temporal_policy.interval_semantics(),
            "items": [item.as_dict() for item in items[:limit]],
            "counts": {
                "facts": sum(1 for item in items if item.kind == "fact"),
                "memories": sum(1 for item in items if item.kind == "memory"),
                "relations": sum(1 for item in items if item.kind == "relation"),
            },
            "history_complete": {
                "facts": True, "memories": True, "relations": False,
            },
        }

    def get_memory_history(
        self, db, tenant_id: str, memory_id: str, *, user_id: str | None,
    ) -> dict[str, Any]:
        """一条记忆的完整版本链；**仅所有者**可读（管理员也不例外）。"""
        memory_uuid = _uuid(memory_id, "memory_id")
        rows = temporal_repository.memory_chain(db, tenant_id, memory_uuid)
        if not rows:
            raise ProvenanceError("memory not found")
        owner = str(rows[0]["user_id"])
        if owner != str(user_id or ""):
            raise ProvenanceAccessDeniedError("memory belongs to another user")
        items = []
        for row in rows:
            item = self._memory_items([row])[0].as_dict()
            item["effective"] = temporal_policy.is_effective(row["status"])
            item["is_current"] = row["tx_to"] is None
            items.append(item)
        return {
            "memory_id": memory_uuid,
            "owner_id": owner,
            "semantics": temporal_policy.interval_semantics(),
            "items": items,
            "total": len(items),
        }

    def get_entity_history(
        self, db, tenant_id: str, entity_id: str, *, user_id: str | None,
        admin: bool = False, limit: int = 100,
    ) -> dict[str, Any]:
        """实体历史：事实版本（含 superseded/retracted 标注）、关系投影与自己的记忆。"""
        entity_uuid = _uuid(entity_id, "entity_id")
        if not graph_acl.can_read_entity(db, tenant_id, user_id, entity_uuid, admin=admin):
            raise EntityUnavailableError("entity not found")
        now = temporal_policy.ensure_aware(None, "now")
        fact_rows = temporal_repository.fact_history_rows(db, tenant_id, entity_uuid, limit=limit)
        fact_items = self._fact_items(db, tenant_id, fact_rows, user_id=user_id, admin=admin)
        fact_items = [
            {**item.as_dict(), "effective": temporal_policy.is_effective(item.status)}
            for item in fact_items
        ]
        relation_items = [
            item.as_dict() for item in self._relation_items(
                db, tenant_id,
                temporal_repository.relation_rows(db, tenant_id, entity_uuid, limit=limit),
                user_id=user_id, admin=admin,
            )
        ]
        memory_ids = self._linked_memory_ids(db, tenant_id, entity_uuid)
        memories = temporal_repository.memory_rows(
            db, tenant_id, user_id=str(user_id or ""), memory_ids=memory_ids,
            valid_at=now, known_at=now, limit=limit,
        )
        return {
            "entity_id": entity_uuid,
            "semantics": temporal_policy.interval_semantics(),
            "facts": fact_items,
            "relations": relation_items,
            "memories": [item.as_dict() for item in self._memory_items(memories)],
            "history_complete": {"facts": True, "relations": False, "memories": True},
        }

    def compare_knowledge_versions(
        self, db, tenant_id: str, entity_id: str, start_time, end_time,
        *, user_id: str | None, admin: bool = False,
    ) -> dict[str, Any]:
        """比较两个时刻各自的知识状态（各自的 valid_at 与 known_at 都取该时刻）。"""
        entity_uuid = _uuid(entity_id, "entity_id")
        if not graph_acl.can_read_entity(db, tenant_id, user_id, entity_uuid, admin=admin):
            raise EntityUnavailableError("entity not found")
        start_time = temporal_policy.ensure_aware(start_time, "start_time")
        end_time = temporal_policy.ensure_aware(end_time, "end_time")

        def snapshot(moment):
            rows = temporal_repository.fact_rows(
                db, tenant_id, entity_id=entity_uuid, valid_at=moment,
                known_at=moment, limit=200,
            )
            return {
                (item.subject_id, item.predicate, item.object_id or item.content): item
                for item in self._fact_items(db, tenant_id, rows, user_id=user_id, admin=admin)
            }

        before, after = snapshot(start_time), snapshot(end_time)
        added = [item.as_dict() for key, item in after.items() if key not in before]
        removed = [item.as_dict() for key, item in before.items() if key not in after]
        return {
            "entity_id": entity_uuid,
            "start_time": start_time.isoformat(),
            "end_time": end_time.isoformat(),
            "known_at_start": start_time.isoformat(),
            "known_at_end": end_time.isoformat(),
            "semantics": temporal_policy.interval_semantics(),
            "added": added,
            "removed": removed,
            "unchanged": len(set(before) & set(after)),
        }

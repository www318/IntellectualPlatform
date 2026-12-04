"""KG-13-03 Memory Provenance 服务。

Provenance 回答“这条 Memory 来自哪里”，与 Graph Evidence（证据如何支持事实）
是两件事。所有写操作写 ``kg_governance_audit``；读取时按调用者重新校验来源访问权，
Provenance 本身不授予任何源数据访问权限。
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from services.api.database import is_integrity_error
from services.knowledge_graph.memory_integration import (
    provenance_policy,
    provenance_repository,
    provenance_resolver,
    repository,
)
from services.knowledge_graph.memory_integration.errors import (
    ProvenanceAccessDeniedError,
    ProvenanceError,
    ProvenanceNotFoundError,
    SourceNotFoundError,
)
from services.knowledge_graph.memory_integration.provenance_models import MemoryProvenance


def _uuid(value: Any, field: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as error:
        raise ProvenanceError(f"{field} must be a UUID") from error


class MemoryProvenanceService:
    """来源关系的创建、撤销与查询。"""

    def _memory(self, db, tenant_id: str, memory_id: str):
        row = repository.fetch_memory(db, tenant_id, _uuid(memory_id, "memory_id"))
        if row is None:
            raise ProvenanceError("memory not found")
        if row["status"] == "deleted":
            raise ProvenanceError(f"memory status {row['status']} cannot carry provenance")
        return row

    def create_provenance(
        self,
        db,
        tenant_id: str,
        memory_id: str,
        source_type: str,
        source_id: str,
        *,
        actor_id: str | None = None,
        source_version: int | None = None,
        relation_type: str = "EXTRACTED_FROM",
        extraction_method: str = "manual",
        extraction_run_id: str | None = None,
        excerpt: str = "",
        reason: str = "",
    ) -> MemoryProvenance:
        """登记来源；重复请求幂等，来源版本变化时保留历史（SUPERSEDED 链）。"""
        memory_uuid = _uuid(memory_id, "memory_id")
        self._memory(db, tenant_id, memory_uuid)
        normalized_type = provenance_policy.normalize_source_type(source_type)
        source_uuid = _uuid(source_id, "source_id")
        resolved = provenance_resolver.resolve_source(
            db, tenant_id, normalized_type, source_uuid, admin=True,
        )
        if not resolved["exists"]:
            raise SourceNotFoundError("source not found in this tenant")

        existing = provenance_repository.find_active(
            db, tenant_id, memory_uuid, normalized_type, source_uuid,
        )
        if existing is not None:
            current = MemoryProvenance.from_row(existing)
            if source_version is None or current.source_version == int(source_version):
                return current  # 幂等
            superseded_id = current.id
            # 先收口旧行再插入新行：有效来源唯一索引不允许两条 ACTIVE 并存。
            provenance_repository.update_provenance(
                db, tenant_id, superseded_id,
                status="SUPERSEDED", updated_at=datetime.now(UTC),
            )
        else:
            superseded_id = None

        try:
            row = provenance_repository.insert_provenance(
                db, tenant_id,
                memory_id=memory_uuid,
                source_type=normalized_type,
                source_id=source_uuid,
                source_version=int(source_version) if source_version is not None else None,
                relation_type=provenance_policy.normalize_relation_type(relation_type),
                extraction_method=provenance_policy.normalize_extraction_method(extraction_method),
                extraction_run_id=(
                    _uuid(extraction_run_id, "extraction_run_id") if extraction_run_id else None
                ),
                excerpt=str(excerpt or "")[:2000],
                created_by=actor_id,
            )
        except Exception as error:
            db.rollback()
            if is_integrity_error(error):
                raise ProvenanceError("provenance could not be created") from error
            raise
        created = MemoryProvenance.from_row(row)
        if superseded_id:
            provenance_repository.update_provenance(
                db, tenant_id, superseded_id, superseded_by=created.id,
            )
        repository.write_audit(
            db, tenant_id, actor_id, "knowledge_graph.memory_provenance.create",
            created.id, {"superseded": superseded_id}, created.as_dict(), reason,
        )
        db.commit()
        return created

    def revoke_provenance(
        self, db, tenant_id: str, provenance_id: str, actor_id: str | None, reason: str = "",
    ) -> MemoryProvenance:
        row = provenance_repository.fetch_provenance(
            db, tenant_id, _uuid(provenance_id, "provenance_id"),
        )
        if row is None:
            raise ProvenanceNotFoundError("provenance not found")
        current = MemoryProvenance.from_row(row)
        if current.status == "REVOKED":
            return current  # 幂等
        provenance_policy.assert_transition(current.status, "REVOKED")
        updated = provenance_repository.update_provenance(
            db, tenant_id, current.id, status="REVOKED", updated_at=datetime.now(UTC),
        )
        revoked = MemoryProvenance.from_row(updated)
        repository.write_audit(
            db, tenant_id, actor_id, "knowledge_graph.memory_provenance.revoke",
            revoked.id, current.as_dict(), revoked.as_dict(), reason,
        )
        db.commit()
        return revoked

    def verify_source_access(
        self, db, tenant_id: str, source_type: str, source_id: str,
        *, user_id: str | None = None, admin: bool = False,
    ) -> dict[str, Any]:
        return provenance_resolver.verify_source_access(
            db, tenant_id, source_type, source_id, user_id=user_id, admin=admin,
        )

    def _view(
        self, db, tenant_id: str, row: dict, *, user_id: str | None, admin: bool,
        memory_owner: str | None = None,
    ) -> dict[str, Any]:
        item = MemoryProvenance.from_row(row)
        resolved = provenance_resolver.resolve_source(
            db, tenant_id, item.source_type, item.source_id,
            user_id=user_id, admin=admin,
        )
        view = item.as_dict()
        view["source_exists"] = resolved["exists"]
        view["accessible"] = resolved["accessible"]
        view["valid"] = item.status == "ACTIVE" and resolved["exists"]
        view["source_label"] = resolved["label"] if resolved["accessible"] else ""
        # 摘录属于来源内容：只有有权访问来源时才返回，Provenance 不授予访问权限。
        if not resolved["accessible"]:
            view["excerpt"] = ""
        return view

    def get_memory_sources(
        self, db, tenant_id: str, memory_id: str,
        *, user_id: str | None = None, admin: bool = False,
    ) -> dict[str, Any]:
        memory = self._memory(db, tenant_id, memory_id)
        owner = str(memory["user_id"])
        if not admin and owner != str(user_id or ""):
            raise ProvenanceAccessDeniedError("memory belongs to another user")
        rows = provenance_repository.list_by_memory(db, tenant_id, _uuid(memory_id, "memory_id"))
        items = [
            self._view(db, tenant_id, row, user_id=user_id, admin=admin, memory_owner=owner)
            for row in rows
        ]
        return {"memory_id": str(memory_id), "items": items, "total": len(items)}

    def get_entity_provenance(
        self, db, tenant_id: str, entity_id: str,
        *, user_id: str | None = None, admin: bool = False,
    ) -> dict[str, Any]:
        """实体关联记忆的来源；只返回调用者自己拥有的记忆（C7）。"""
        rows, _ = repository.list_links(
            db, tenant_id, entity_id=_uuid(entity_id, "entity_id"), limit=200, offset=0,
        )
        memory_ids = [
            row["memory_id"] for row in rows
            if row["status"] in ("PENDING", "CONFIRMED")
        ]
        memories = repository.memory_briefs(db, tenant_id, memory_ids)
        caller = str(user_id or "")
        owned = {
            memory_id: brief for memory_id, brief in memories.items()
            if str(brief["user_id"]) == caller
        }
        rows = provenance_repository.list_by_memory_ids(db, tenant_id, list(owned))
        items = [
            {
                **self._view(
                    db, tenant_id, row, user_id=user_id, admin=admin, memory_owner=caller,
                ),
                "memory_kind": owned[str(row["memory_id"])]["kind"],
            }
            for row in rows if str(row["memory_id"]) in owned
        ]
        return {"entity_id": str(entity_id), "items": items, "total": len(items)}

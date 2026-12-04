"""KG-13-02 Memory Entity Mapping 服务。

约束：
- 租户身份来自可信执行上下文（``db`` 已按租户连接），调用方不能伪造租户。
- 新建映射永远是 ``PENDING``；只有显式确认才进入 ``CONFIRMED``。
- 历史不可覆盖：拒绝/撤销只改状态，不删除行。
- 所有写操作写 ``kg_governance_audit``。
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from services.api.database import is_integrity_error
from services.knowledge_graph.memory_integration import (
    entity_resolver,
    mapping_policy,
    repository,
)
from services.knowledge_graph.memory_integration.errors import (
    CrossTenantError,
    DuplicateMappingError,
    EntityUnavailableError,
    MappingError,
    MappingNotFoundError,
)
from services.knowledge_graph.memory_integration.models import (
    MappingCandidate,
    MemoryEntityLink,
)


def _uuid(value: Any, field: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as error:
        raise MappingError(f"{field} must be a UUID") from error


class MemoryEntityMappingService:
    """Memory 与 Graph Entity 的映射闭环（解析 / 建映射 / 确认 / 拒绝 / 撤销 / 查询）。"""

    def __init__(self, resolver=None) -> None:
        self._resolver = resolver or entity_resolver.resolve_candidates

    # ---------------------------------------------------------------- 读取
    def _memory(self, db, tenant_id: str, memory_id: str):
        row = repository.fetch_memory(db, tenant_id, _uuid(memory_id, "memory_id"))
        mapping_policy.require_linkable_memory(row, tenant_id)
        return row

    def resolve_candidates(
        self, db, tenant_id: str, memory_id: str, *, limit: int = 10,
    ) -> list[MappingCandidate]:
        """只解析候选，不写库；歧义候选只标记。"""
        memory = self._memory(db, tenant_id, memory_id)
        return self._resolver(db, tenant_id, memory, limit=limit)

    def get_link(self, db, tenant_id: str, link_id: str) -> MemoryEntityLink:
        row = repository.fetch_link(db, tenant_id, _uuid(link_id, "link_id"))
        if row is None:
            raise MappingNotFoundError("mapping not found")
        return MemoryEntityLink.from_row(row)

    def list_links(
        self,
        db,
        tenant_id: str,
        *,
        memory_id: str | None = None,
        entity_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        rows, total = repository.list_links(
            db, tenant_id,
            memory_id=_uuid(memory_id, "memory_id") if memory_id else None,
            entity_id=_uuid(entity_id, "entity_id") if entity_id else None,
            status=mapping_policy.normalize_status_filter(status),
            limit=max(1, min(int(limit), 200)),
            offset=max(0, int(offset)),
        )
        return {
            "items": [MemoryEntityLink.from_row(row).as_dict() for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    # ---------------------------------------------------------------- 写入
    def _entity(self, db, tenant_id: str, entity_id: str) -> tuple[str, str | None, dict]:
        entity_id = _uuid(entity_id, "entity_id")
        row = repository.fetch_entity(db, tenant_id, entity_id)
        if row is None:
            raise EntityUnavailableError("entity not found")
        if row["status"] == "MERGED":
            canonical_id, original_id = repository.canonical_entity(db, tenant_id, entity_id)
            canonical = repository.fetch_entity(db, tenant_id, canonical_id)
            if canonical is None:
                raise EntityUnavailableError("merged entity target not found")
            mapping_policy.require_linkable_entity(canonical, tenant_id)
            return canonical_id, original_id, dict(canonical)
        mapping_policy.require_linkable_entity(row, tenant_id)
        return entity_id, None, dict(row)

    def create_mapping(
        self,
        db,
        tenant_id: str,
        memory_id: str,
        entity_id: str,
        link_type: str = "MANUAL",
        *,
        actor_id: str | None = None,
        confidence: float | None = None,
        evidence_ref: str | None = None,
        matched_value: str = "",
        reason: str = "",
    ) -> MemoryEntityLink:
        """建立 ``PENDING`` 映射；已存在有效映射时幂等返回。"""
        self._memory(db, tenant_id, memory_id)
        normalized_type = mapping_policy.normalize_link_type(link_type)
        canonical_id, redirected_from, entity = self._entity(db, tenant_id, entity_id)
        existing = repository.find_active_link(
            db, tenant_id, _uuid(memory_id, "memory_id"), canonical_id,
        )
        if existing is not None:
            return MemoryEntityLink.from_row(existing)
        if evidence_ref:
            evidence_id = _uuid(evidence_ref, "evidence_ref")
            row = db.execute(
                "SELECT id FROM entity_relation_evidence WHERE tenant_id=? AND id=?",
                (tenant_id, evidence_id),
            ).fetchone()
            if row is None:
                raise MappingError("evidence_ref not found in this tenant")
        else:
            evidence_id = None
        resolved_confidence = mapping_policy.default_confidence(normalized_type, confidence)
        memory_uuid = _uuid(memory_id, "memory_id")
        try:
            row = repository.insert_link(
                db, tenant_id,
                memory_id=memory_uuid,
                entity_id=canonical_id,
                link_type=normalized_type,
                confidence=resolved_confidence,
                status="PENDING",
                match_basis=mapping_policy.BASIS_BY_TYPE[normalized_type],
                matched_value=str(matched_value or entity["name"])[:200],
                evidence_ref=evidence_id,
                created_by=actor_id,
            )
        except Exception as error:
            db.rollback()
            if not is_integrity_error(error):
                raise
            # 复合外键拒绝跨租户；部分唯一索引拒绝重复的有效映射。
            if repository.find_active_link(db, tenant_id, memory_uuid, canonical_id) is not None:
                raise DuplicateMappingError("an active mapping already exists") from error
            raise CrossTenantError(
                "memory and entity must belong to the same tenant",
            ) from error
        link = MemoryEntityLink.from_row(row)
        repository.write_audit(
            db, tenant_id, actor_id, "knowledge_graph.memory_link.create", link.id,
            {},
            {**link.as_dict(), "redirected_from": redirected_from},
            reason,
        )
        db.commit()
        return link

    def create_candidates(
        self, db, tenant_id: str, memory_id: str, *, actor_id: str | None = None,
        limit: int = 10, reason: str = "",
    ) -> list[MemoryEntityLink]:
        """把非歧义候选落成 ``PENDING`` 映射；歧义候选必须人工处理。"""
        memory = self._memory(db, tenant_id, memory_id)
        created: list[MemoryEntityLink] = []
        for candidate in self._resolver(db, tenant_id, memory, limit=limit):
            if candidate.ambiguous:
                continue  # 同名不同实体：要求人工消歧，不自动建映射
            link = self.create_mapping(
                db, tenant_id, memory_id, candidate.entity_id, candidate.link_type,
                actor_id=actor_id,
                confidence=candidate.confidence,
                matched_value=candidate.matched_value,
                reason=reason or "auto candidate",
            )
            created.append(link)
        return created

    def _transition(
        self, db, tenant_id: str, link_id: str, target: str,
        actor_id: str | None, action: str, reason: str,
    ) -> MemoryEntityLink:
        row = repository.fetch_link(db, tenant_id, _uuid(link_id, "link_id"))
        if row is None:
            raise MappingNotFoundError("mapping not found")
        current = MemoryEntityLink.from_row(row)
        if current.status == target:
            return current  # 幂等
        mapping_policy.assert_transition(current.status, target)
        updated = repository.update_link(
            db, tenant_id, current.id, status=target, updated_at=datetime.now(UTC),
        )
        link = MemoryEntityLink.from_row(updated)
        repository.write_audit(
            db, tenant_id, actor_id, action, link.id,
            current.as_dict(), link.as_dict(), reason,
        )
        db.commit()
        return link

    def confirm_mapping(
        self, db, tenant_id: str, link_id: str, actor_id: str | None, reason: str = "",
    ) -> MemoryEntityLink:
        return self._transition(
            db, tenant_id, link_id, "CONFIRMED", actor_id,
            "knowledge_graph.memory_link.confirm", reason,
        )

    def reject_mapping(
        self, db, tenant_id: str, link_id: str, actor_id: str | None, reason: str = "",
    ) -> MemoryEntityLink:
        return self._transition(
            db, tenant_id, link_id, "REJECTED", actor_id,
            "knowledge_graph.memory_link.reject", reason,
        )

    def revoke_mapping(
        self, db, tenant_id: str, link_id: str, actor_id: str | None, reason: str = "",
    ) -> MemoryEntityLink:
        return self._transition(
            db, tenant_id, link_id, "REVOKED", actor_id,
            "knowledge_graph.memory_link.revoke", reason,
        )

"""KG-13 映射层的数据结构（不依赖 ORM，遵循仓库现有 dict/row 风格）。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


@dataclass(frozen=True)
class MappingCandidate:
    """一条 Memory 对一个 Graph Entity 的匹配候选。"""

    entity_id: str
    name: str
    entity_type: str
    status: str
    link_type: str
    match_basis: str
    matched_value: str
    confidence: float
    ambiguous: bool = False
    redirected_from: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "name": self.name,
            "entity_type": self.entity_type,
            "status": self.status,
            "link_type": self.link_type,
            "match_basis": self.match_basis,
            "matched_value": self.matched_value,
            "confidence": self.confidence,
            "ambiguous": self.ambiguous,
            "redirected_from": self.redirected_from,
        }


@dataclass(frozen=True)
class MemoryEntityLink:
    """memory_entity_links 的一行。"""

    id: str
    tenant_id: str
    memory_id: str
    entity_id: str
    link_type: str
    confidence: float
    status: str
    match_basis: str
    matched_value: str
    evidence_ref: str | None
    created_by: str | None
    created_at: Any
    updated_at: Any
    superseded_by: str | None

    @classmethod
    def from_row(cls, row: Any) -> "MemoryEntityLink":
        item = dict(row)
        return cls(
            id=str(item["id"]),
            tenant_id=str(item["tenant_id"]),
            memory_id=str(item["memory_id"]),
            entity_id=str(item["entity_id"]),
            link_type=item["link_type"],
            confidence=float(item["confidence"]),
            status=item["status"],
            match_basis=item["match_basis"],
            matched_value=item["matched_value"],
            evidence_ref=str(item["evidence_ref"]) if item.get("evidence_ref") else None,
            created_by=str(item["created_by"]) if item.get("created_by") else None,
            created_at=_iso(item.get("created_at")),
            updated_at=_iso(item.get("updated_at")),
            superseded_by=str(item["superseded_by"]) if item.get("superseded_by") else None,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "memory_id": self.memory_id,
            "entity_id": self.entity_id,
            "link_type": self.link_type,
            "confidence": self.confidence,
            "status": self.status,
            "match_basis": self.match_basis,
            "matched_value": self.matched_value,
            "evidence_ref": self.evidence_ref,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "superseded_by": self.superseded_by,
        }

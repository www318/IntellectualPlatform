"""KG-13-03 Provenance 数据结构。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


@dataclass(frozen=True)
class MemoryProvenance:
    """memory_provenance 的一行。"""

    id: str
    tenant_id: str
    memory_id: str
    source_type: str
    source_id: str
    source_version: int | None
    relation_type: str
    extraction_method: str
    extraction_run_id: str | None
    excerpt: str
    status: str
    created_by: str | None
    created_at: Any
    updated_at: Any
    superseded_by: str | None

    @classmethod
    def from_row(cls, row: Any) -> "MemoryProvenance":
        item = dict(row)
        return cls(
            id=str(item["id"]),
            tenant_id=str(item["tenant_id"]),
            memory_id=str(item["memory_id"]),
            source_type=item["source_type"],
            source_id=str(item["source_id"]),
            source_version=int(item["source_version"]) if item.get("source_version") is not None else None,
            relation_type=item["relation_type"],
            extraction_method=item["extraction_method"],
            extraction_run_id=str(item["extraction_run_id"]) if item.get("extraction_run_id") else None,
            excerpt=item.get("excerpt", ""),
            status=item["status"],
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
            "source_type": self.source_type,
            "source_id": self.source_id,
            "source_version": self.source_version,
            "relation_type": self.relation_type,
            "extraction_method": self.extraction_method,
            "extraction_run_id": self.extraction_run_id,
            "excerpt": self.excerpt,
            "status": self.status,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "superseded_by": self.superseded_by,
        }

"""KG-13-04 时间模型数据结构。

统一语义：所有时间区间都是**左闭右开** ``[from, to)``。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


@dataclass(frozen=True)
class TemporalQuery:
    """一次时间查询：现实有效时间 + 系统认知时间。"""

    valid_at: Any
    known_at: Any
    entity_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid_at": _iso(self.valid_at),
            "known_at": _iso(self.known_at),
            "entity_id": self.entity_id,
        }


@dataclass(frozen=True)
class TemporalItem:
    """统一的时间条目：Memory / Fact / Relation 投影。"""

    kind: str  # memory | fact | relation
    id: str
    status: str
    valid_from: Any
    valid_to: Any
    tx_from: Any
    tx_to: Any
    content: str = ""
    subject_id: str | None = None
    object_id: str | None = None
    predicate: str = ""
    confidence: float | None = None
    owner_id: str | None = None
    access_scope: str = ""
    temporal_source: str = ""
    history_complete: bool = True
    citations: tuple = ()
    superseded_by: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "id": self.id,
            "status": self.status,
            "content": self.content,
            "subject_id": self.subject_id,
            "object_id": self.object_id,
            "predicate": self.predicate,
            "confidence": self.confidence,
            "owner_id": self.owner_id,
            "valid_from": _iso(self.valid_from),
            "valid_to": _iso(self.valid_to),
            "tx_from": _iso(self.tx_from),
            "tx_to": _iso(self.tx_to),
            "access_scope": self.access_scope,
            "temporal_source": self.temporal_source,
            "history_complete": self.history_complete,
            "citations": list(self.citations),
            "superseded_by": self.superseded_by,
        }

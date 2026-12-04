"""KG-13 映射策略：类型、状态机、置信度与可关联性判断。

映射置信度只表达“记忆与实体的匹配程度”，不代表事实真实性。
"""
from __future__ import annotations

from datetime import UTC, datetime

from services.knowledge_graph.memory_integration.errors import (
    EntityUnavailableError,
    InvalidTransitionError,
    MappingError,
    MemoryUnavailableError,
)

LINK_TYPES = ("EXACT", "ALIAS", "SEMANTIC", "CONTEXTUAL", "MANUAL")
STATUSES = ("PENDING", "CONFIRMED", "REJECTED", "SUPERSEDED", "REVOKED")
ACTIVE_STATUSES = ("PENDING", "CONFIRMED")

TRANSITIONS: dict[str, set[str]] = {
    "PENDING": {"CONFIRMED", "REJECTED", "REVOKED"},
    "CONFIRMED": {"REVOKED", "SUPERSEDED"},
    "REJECTED": set(),
    "REVOKED": set(),
    "SUPERSEDED": set(),
}

BASIS_BY_TYPE = {
    "EXACT": "name",
    "ALIAS": "alias",
    "SEMANTIC": "semantic",
    "CONTEXTUAL": "context",
    "MANUAL": "manual",
}
DEFAULT_CONFIDENCE = {
    "EXACT": 1.0,
    "ALIAS": 0.9,
    "SEMANTIC": 0.8,
    "CONTEXTUAL": 0.6,
    "MANUAL": 1.0,
}
SEMANTIC_CONFIDENCE_CAP = 0.85


def normalize_link_type(value: str) -> str:
    link_type = str(value or "").strip().upper()
    if link_type not in LINK_TYPES:
        raise MappingError(f"link_type must be one of {', '.join(LINK_TYPES)}")
    return link_type


def normalize_status_filter(value: str | None) -> str | None:
    if value is None or str(value).strip().upper() in {"", "ALL"}:
        return None
    status = str(value).strip().upper()
    if status not in STATUSES:
        raise MappingError(f"status must be one of {', '.join(STATUSES)}")
    return status


def default_confidence(link_type: str, provided: float | None = None, similarity: float | None = None) -> float:
    if provided is not None:
        try:
            value = float(provided)
        except (TypeError, ValueError) as error:
            raise MappingError("confidence must be a number") from error
        if not 0.0 <= value <= 1.0:
            raise MappingError("confidence must be between 0 and 1")
        return round(value, 4)
    if link_type == "SEMANTIC" and similarity is not None:
        return round(min(SEMANTIC_CONFIDENCE_CAP, max(0.0, float(similarity))), 4)
    return DEFAULT_CONFIDENCE[link_type]


def assert_transition(current: str, target: str) -> None:
    if current == target:
        return  # 幂等
    if target not in TRANSITIONS.get(current, set()):
        raise InvalidTransitionError(f"cannot move mapping from {current} to {target}")


def require_linkable_memory(row, tenant_id: str) -> None:
    if row is None:
        raise MemoryUnavailableError("memory not found")
    if str(row["tenant_id"]) != str(tenant_id):
        raise MemoryUnavailableError("memory not found")
    if row["status"] != "active":
        raise MemoryUnavailableError(f"memory status {row['status']} cannot be linked")
    expires_at = row["expires_at"]
    if expires_at is not None and expires_at <= datetime.now(UTC):
        raise MemoryUnavailableError("memory has expired")


def require_linkable_entity(row, tenant_id: str) -> None:
    if row is None:
        raise EntityUnavailableError("entity not found")
    if str(row["tenant_id"]) != str(tenant_id):
        raise EntityUnavailableError("entity not found")
    if row["status"] != "ACTIVE":
        raise EntityUnavailableError(f"entity status {row['status']} cannot be linked")

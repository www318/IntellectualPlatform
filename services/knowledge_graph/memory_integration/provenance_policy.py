"""KG-13-03 Provenance 策略：来源类型、关系类型与状态机。"""
from __future__ import annotations

from services.knowledge_graph.memory_integration.errors import (
    InvalidTransitionError,
    ProvenanceError,
)

SOURCE_TYPES = ("MEMORY", "CONVERSATION", "RUN", "DOCUMENT", "GRAPH_EVIDENCE")
RELATION_TYPES = ("EXTRACTED_FROM", "SUPPORTED_BY", "DERIVED_FROM", "REVIEWED_BY")
EXTRACTION_METHODS = ("rules", "llm", "manual", "import")
STATUSES = ("ACTIVE", "REVOKED", "SUPERSEDED")

TRANSITIONS: dict[str, set[str]] = {
    "ACTIVE": {"REVOKED", "SUPERSEDED"},
    "REVOKED": set(),
    "SUPERSEDED": set(),
}


def normalize_source_type(value: str) -> str:
    source_type = str(value or "").strip().upper()
    if source_type not in SOURCE_TYPES:
        raise ProvenanceError(f"source_type must be one of {', '.join(SOURCE_TYPES)}")
    return source_type


def normalize_relation_type(value: str) -> str:
    relation_type = str(value or "").strip().upper() or "EXTRACTED_FROM"
    if relation_type not in RELATION_TYPES:
        raise ProvenanceError(f"relation_type must be one of {', '.join(RELATION_TYPES)}")
    return relation_type


def normalize_extraction_method(value: str) -> str:
    method = str(value or "").strip().lower() or "manual"
    if method not in EXTRACTION_METHODS:
        raise ProvenanceError(
            f"extraction_method must be one of {', '.join(EXTRACTION_METHODS)}",
        )
    return method


def assert_transition(current: str, target: str) -> None:
    if current == target:
        return  # 幂等
    if target not in TRANSITIONS.get(current, set()):
        raise InvalidTransitionError(f"cannot move provenance from {current} to {target}")

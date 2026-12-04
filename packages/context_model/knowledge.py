"""KG-01 统一知识契约：Entity / Alias / Relationship / Evidence / Ontology。

契约与 ``facts`` 的双时态命名保持一致：

* ``valid_from`` / ``valid_to``：事实在现实世界中生效的区间；
* ``tx_from`` / ``tx_to``：IPX 记录或废止它的系统时间。

这里只定义跨服务的数据形状与校验规则，不承担数据库写入。ID 为空时自动生成
UUID，但调用方恢复历史记录必须显式传入原 ID——ID 一旦分配就不能随名称变化。
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Mapping

from .names import normalize_name

ENTITY_STATUSES = frozenset({"ACTIVE", "MERGED", "RETIRED"})
ALIAS_STATUSES = frozenset({"PROPOSED", "APPROVED", "REJECTED", "RETIRED"})
RELATIONSHIP_STATUSES = frozenset({"ACTIVE", "SUPERSEDED", "RETRACTED"})
EVIDENCE_STATUSES = frozenset({"ACTIVE", "RETRACTED"})
ONTOLOGY_STATUSES = frozenset({"DRAFT", "ACTIVE", "RETIRED"})
BUILD_STATUSES = frozenset({"PENDING", "RUNNING", "COMPLETED", "FAILED"})


def _uuid(value: str, name: str) -> str:
    value = str(value or "").strip()
    if not value:
        raise ValueError(f"{name} is required")
    return value


def _text(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _confidence(value: float) -> float:
    if not 0.0 <= float(value) <= 1.0:
        raise ValueError("confidence must be within 0..1")
    return float(value)


def _aware(moment: datetime | None, name: str) -> datetime | None:
    if moment is not None and moment.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")
    return moment


def _window(start: datetime | None, end: datetime | None, name: str) -> None:
    if start is not None and end is not None and end < start:
        raise ValueError(f"{name}: end must not be before start")


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


@dataclass(frozen=True, slots=True)
class Entity:
    tenant_id: str
    entity_type: str
    canonical_name: str
    entity_id: str = ""
    description: str = ""
    properties: Mapping[str, Any] = field(default_factory=dict)
    status: str = "ACTIVE"
    ontology_version: int = 1
    version: int = 1
    merged_into_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        _uuid(self.tenant_id, "tenant_id")
        _text(self.entity_type, "entity_type")
        _text(self.canonical_name, "canonical_name")
        if self.status not in ENTITY_STATUSES:
            raise ValueError(f"unsupported entity status: {self.status}")
        if self.ontology_version < 1 or self.version < 1:
            raise ValueError("ontology_version and version must be >= 1")
        if self.status == "MERGED" and not self.merged_into_id:
            raise ValueError("a MERGED entity requires merged_into_id")
        if self.merged_into_id and self.merged_into_id == self.entity_id:
            raise ValueError("an entity cannot merge into itself")
        object.__setattr__(self, "entity_id", self.entity_id or uuid.uuid4().hex)
        object.__setattr__(self, "created_at", _aware(self.created_at, "created_at"))
        object.__setattr__(self, "updated_at", _aware(self.updated_at, "updated_at"))

    def to_dict(self) -> dict:
        return {
            "id": self.entity_id,
            "tenant_id": self.tenant_id,
            "entity_type": self.entity_type,
            "canonical_name": self.canonical_name,
            "description": self.description,
            "properties": dict(self.properties),
            "status": self.status,
            "ontology_version": self.ontology_version,
            "version": self.version,
            "merged_into_id": self.merged_into_id,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
        }


@dataclass(frozen=True, slots=True)
class EntityAlias:
    tenant_id: str
    entity_id: str
    alias: str
    alias_id: str = ""
    normalized_alias: str = ""
    language: str = ""
    source: str = ""
    confidence: float = 1.0
    status: str = "APPROVED"

    def __post_init__(self) -> None:
        _uuid(self.tenant_id, "tenant_id")
        _uuid(self.entity_id, "entity_id")
        _text(self.alias, "alias")
        normalized = self.normalized_alias or normalize_name(self.alias)
        if not normalized:
            raise ValueError("alias normalizes to an empty string")
        if self.status not in ALIAS_STATUSES:
            raise ValueError(f"unsupported alias status: {self.status}")
        object.__setattr__(self, "normalized_alias", normalized)
        object.__setattr__(self, "confidence", _confidence(self.confidence))
        object.__setattr__(self, "alias_id", self.alias_id or uuid.uuid4().hex)

    def to_dict(self) -> dict:
        return {
            "id": self.alias_id,
            "tenant_id": self.tenant_id,
            "entity_id": self.entity_id,
            "alias": self.alias,
            "normalized_alias": self.normalized_alias,
            "language": self.language,
            "source": self.source,
            "confidence": self.confidence,
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class Relationship:
    tenant_id: str
    subject_entity_id: str
    predicate: str
    object_entity_id: str
    relationship_id: str = ""
    status: str = "ACTIVE"
    confidence: float = 1.0
    properties: Mapping[str, Any] = field(default_factory=dict)
    ontology_version: int = 1
    version: int = 1
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    tx_from: datetime = field(default_factory=lambda: datetime.now(UTC))
    tx_to: datetime | None = None

    def __post_init__(self) -> None:
        _uuid(self.tenant_id, "tenant_id")
        _uuid(self.subject_entity_id, "subject_entity_id")
        _uuid(self.object_entity_id, "object_entity_id")
        _text(self.predicate, "predicate")
        if self.subject_entity_id == self.object_entity_id:
            raise ValueError("a relationship cannot point at itself")
        if self.status not in RELATIONSHIP_STATUSES:
            raise ValueError(f"unsupported relationship status: {self.status}")
        _window(self.valid_from, self.valid_to, "valid window")
        _window(self.tx_from, self.tx_to, "tx window")
        for name in ("valid_from", "valid_to", "tx_from", "tx_to"):
            _aware(getattr(self, name), name)
        object.__setattr__(self, "relationship_id", self.relationship_id or uuid.uuid4().hex)
        object.__setattr__(self, "confidence", _confidence(self.confidence))

    def to_dict(self) -> dict:
        return {
            "id": self.relationship_id,
            "tenant_id": self.tenant_id,
            "subject_entity_id": self.subject_entity_id,
            "predicate": self.predicate,
            "object_entity_id": self.object_entity_id,
            "status": self.status,
            "confidence": self.confidence,
            "properties": dict(self.properties),
            "ontology_version": self.ontology_version,
            "version": self.version,
            "valid_from": _iso(self.valid_from),
            "valid_to": _iso(self.valid_to),
            "tx_from": _iso(self.tx_from),
            "tx_to": _iso(self.tx_to),
        }


@dataclass(frozen=True, slots=True)
class Evidence:
    tenant_id: str
    relation_id: str
    document_id: str
    evidence_id: str = ""
    source_type: str = "document"
    source_id: str | None = None
    source_version: int | None = None
    chunk_id: str | None = None
    extraction_run_id: str | None = None
    excerpt: str = ""
    excerpt_hash: str = ""
    page_start: int | None = None
    page_end: int | None = None
    confidence: float = 1.0
    status: str = "ACTIVE"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        _uuid(self.tenant_id, "tenant_id")
        _uuid(self.relation_id, "relation_id")
        _uuid(self.document_id, "document_id")
        if self.status not in EVIDENCE_STATUSES:
            raise ValueError(f"unsupported evidence status: {self.status}")
        if self.page_start is not None and self.page_end is not None and self.page_end < self.page_start:
            raise ValueError("page_end must not be before page_start")
        digest = self.excerpt_hash
        if not digest and self.excerpt:
            digest = hashlib.sha256(self.excerpt.encode("utf-8")).hexdigest()
        object.__setattr__(self, "evidence_id", self.evidence_id or uuid.uuid4().hex)
        object.__setattr__(self, "excerpt_hash", digest)
        object.__setattr__(self, "confidence", _confidence(self.confidence))
        object.__setattr__(self, "created_at", _aware(self.created_at, "created_at"))

    def to_dict(self) -> dict:
        return {
            "id": self.evidence_id,
            "tenant_id": self.tenant_id,
            "relation_id": self.relation_id,
            "document_id": self.document_id,
            "source_type": self.source_type,
            "source_id": self.source_id,
            "source_version": self.source_version,
            "chunk_id": self.chunk_id,
            "extraction_run_id": self.extraction_run_id,
            "excerpt": self.excerpt,
            "excerpt_hash": self.excerpt_hash,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "confidence": self.confidence,
            "status": self.status,
            "created_at": _iso(self.created_at),
        }


@dataclass(frozen=True, slots=True)
class Ontology:
    tenant_id: str
    name: str
    version: int
    schema: Mapping[str, Any] = field(default_factory=dict)
    ontology_id: str = ""
    status: str = "ACTIVE"
    created_by: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        _uuid(self.tenant_id, "tenant_id")
        _text(self.name, "name")
        if not isinstance(self.version, int) or self.version < 1:
            raise ValueError("ontology version must be a positive integer")
        if not isinstance(self.schema, Mapping):
            raise ValueError("ontology schema must be a mapping")
        if self.status not in ONTOLOGY_STATUSES:
            raise ValueError(f"unsupported ontology status: {self.status}")
        object.__setattr__(self, "ontology_id", self.ontology_id or uuid.uuid4().hex)
        object.__setattr__(self, "created_at", _aware(self.created_at, "created_at"))

    def to_dict(self) -> dict:
        return {
            "id": self.ontology_id,
            "tenant_id": self.tenant_id,
            "name": self.name,
            "version": self.version,
            "schema": dict(self.schema),
            "status": self.status,
            "created_by": self.created_by,
            "created_at": _iso(self.created_at),
        }

"""IPX 统一事件模型（文档 §14.2）。

所有跨服务事件共用一个信封，Kafka Topic 按领域划分。信封不可变：构造完成
后 event_id、tenant_id、aggregate_version 等溯源字段不能被消费者改写，
否则幂等键和因果链都会失真。

``dedupe_key`` 对应数据库唯一约束。文档明确 Outbox 不保证严格一次投递，
消费者必须以它为幂等键，而不是依赖消息只到达一次。
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Mapping

_EVENT_TYPE = re.compile(
    r"^(?P<domain>[a-z][a-z0-9]*)\.(?P<entity>[a-z][a-z0-9_]*)\.(?P<action>[a-z][a-z0-9_]*)$"
)

#: §14.2 建议的领域 Topic。未登记的领域不允许发布，避免各服务自造主题。
TOPIC_BY_DOMAIN: dict[str, str] = {
    "connector": "ipx.connector.events",
    "document": "ipx.document.events",
    "knowledge": "ipx.knowledge.events",
    "context": "ipx.context.events",
    "agent": "ipx.agent.events",
    "tool": "ipx.tool.events",
    "workflow": "ipx.workflow.events",
    "skill": "ipx.skill.events",
    "audit": "ipx.audit.events",
}
DEAD_LETTER_TOPIC = "ipx.dead-letter.events"

MAX_PAYLOAD_BYTES = 1024 * 1024

#: 事件里不应出现的凭据字段。payload 是长期留存、跨服务复制的内容。
_SECRET_KEYS = frozenset(
    {"password", "passwd", "secret", "api_key", "apikey", "access_token", "refresh_token", "authorization"}
)


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class EventEnvelope:
    """一条领域事件的完整信封。

    ``aggregate_version`` 是聚合的单调版本号，和 ``aggregate_id`` 一起构成
    业务幂等键；``correlation_id`` 串起一次业务请求的全部事件，
    ``causation_id`` 指向上一条直接原因事件。
    """

    event_type: str
    tenant_id: str
    source: str
    aggregate_id: str
    aggregate_version: int
    payload: Mapping[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    correlation_id: str = ""
    causation_id: str = ""
    schema_version: int = 1
    occurred_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        match = _EVENT_TYPE.match(self.event_type)
        if not match:
            raise ValueError(
                "event_type must be '<domain>.<entity>.<action>' in lower_snake_case"
            )
        if match["domain"] not in TOPIC_BY_DOMAIN:
            raise ValueError(f"unknown event domain: {match['domain']}")
        for name in ("tenant_id", "source", "aggregate_id", "event_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        if not isinstance(self.aggregate_version, int) or self.aggregate_version < 1:
            raise ValueError("aggregate_version must be an integer >= 1")
        if not isinstance(self.schema_version, int) or self.schema_version < 1:
            raise ValueError("schema_version must be an integer >= 1")
        if not isinstance(self.payload, Mapping):
            raise ValueError("payload must be a mapping")
        leaked = _SECRET_KEYS.intersection(str(key).lower() for key in self.payload)
        if leaked:
            raise ValueError(f"payload must not carry credentials: {sorted(leaked)}")
        try:
            encoded = json.dumps(dict(self.payload), ensure_ascii=False)
        except TypeError as error:
            raise ValueError(f"payload must be JSON serializable: {error}") from error
        if len(encoded.encode()) > MAX_PAYLOAD_BYTES:
            raise ValueError("payload exceeds 1 MiB; put the artifact in RustFS and publish a reference")
        if self.occurred_at.tzinfo is None:
            raise ValueError("occurred_at must be timezone-aware")

    @property
    def domain(self) -> str:
        return self.event_type.split(".", 1)[0]

    @property
    def topic(self) -> str:
        return TOPIC_BY_DOMAIN[self.domain]

    @property
    def dedupe_key(self) -> str:
        """消费端幂等键，对应 (tenant_id, event_type, aggregate_id, version) 唯一约束。"""
        return f"{self.tenant_id}:{self.event_type}:{self.aggregate_id}:{self.aggregate_version}"

    def derive(self, event_type: str, payload: Mapping[str, Any], *, source: str | None = None,
               aggregate_id: str | None = None, aggregate_version: int | None = None) -> EventEnvelope:
        """由当前事件派生后续事件，自动继承租户并建立因果链。"""
        return replace(
            self,
            event_type=event_type,
            payload=payload,
            source=source or self.source,
            aggregate_id=aggregate_id or self.aggregate_id,
            aggregate_version=aggregate_version or self.aggregate_version,
            event_id=uuid.uuid4().hex,
            causation_id=self.event_id,
            correlation_id=self.correlation_id or self.event_id,
            occurred_at=utcnow(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "tenant_id": self.tenant_id,
            "source": self.source,
            "aggregate_id": self.aggregate_id,
            "aggregate_version": self.aggregate_version,
            "correlation_id": self.correlation_id,
            "causation_id": self.causation_id,
            "schema_version": self.schema_version,
            "occurred_at": self.occurred_at.isoformat(),
            "payload": dict(self.payload),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EventEnvelope:
        occurred = data.get("occurred_at")
        if isinstance(occurred, str):
            occurred_at = datetime.fromisoformat(occurred)
        elif isinstance(occurred, datetime):
            occurred_at = occurred
        else:
            raise ValueError("occurred_at must be an ISO-8601 string or datetime")
        return cls(
            event_type=data["event_type"],
            tenant_id=data["tenant_id"],
            source=data["source"],
            aggregate_id=data["aggregate_id"],
            aggregate_version=int(data["aggregate_version"]),
            payload=dict(data.get("payload") or {}),
            event_id=data.get("event_id") or uuid.uuid4().hex,
            correlation_id=data.get("correlation_id") or "",
            causation_id=data.get("causation_id") or "",
            schema_version=int(data.get("schema_version") or 1),
            occurred_at=occurred_at,
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))

"""Transactional Outbox 与消费幂等（文档 §14.1）。

Outbox 的语义是「至少一次」，不是「恰好一次」：

* 业务事务内同时写业务表和 outbox 记录，提交后 Relay 再发 Kafka；
* 发布失败只能重试，重试就会重复投递；
* 因此消费者必须用 ``EventEnvelope.dedupe_key`` 做幂等，不能假设只到达一次。

这里的实现刻意让「发布成功」和「标记已发布」分成两步：如果进程在两者之间
崩溃，消息会被重复发送——这正是文档要求的失败方向（宁可重复，不可丢失）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Iterable

from .envelope import EventEnvelope, utcnow

Publisher = Callable[[EventEnvelope], None]


class DuplicateEventError(ValueError):
    """同一幂等键用不同内容重复登记——属于调用方缺陷，而不是重试。"""


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 8
    base_delay: float = 1.0
    max_delay: float = 300.0
    multiplier: float = 2.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay <= 0 or self.max_delay < self.base_delay:
            raise ValueError("delays must be positive and max_delay >= base_delay")
        if self.multiplier < 1:
            raise ValueError("multiplier must be >= 1")

    def delay(self, attempt: int) -> float:
        """第 ``attempt`` 次失败后的等待秒数，带指数退避上限。"""
        if attempt < 1:
            raise ValueError("attempt starts at 1")
        return min(self.max_delay, self.base_delay * math.pow(self.multiplier, attempt - 1))


@dataclass
class OutboxRecord:
    envelope: EventEnvelope
    attempts: int = 0
    next_attempt_at: datetime = field(default_factory=utcnow)
    published_at: datetime | None = None
    last_error: str | None = None

    @property
    def pending(self) -> bool:
        return self.published_at is None

    def to_dict(self) -> dict:
        return {
            "event": self.envelope.to_dict(),
            "attempts": self.attempts,
            "next_attempt_at": self.next_attempt_at.isoformat(),
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "last_error": self.last_error,
        }


@dataclass(frozen=True, slots=True)
class RelayReport:
    published: int = 0
    failed: int = 0
    dead_lettered: int = 0


class Outbox:
    """内存版 Outbox，语义与 PostgreSQL 表 + Relay 一致。"""

    def __init__(self, retry: RetryPolicy | None = None) -> None:
        self.retry = retry or RetryPolicy()
        self.records: list[OutboxRecord] = []
        self.dead_letters: list[OutboxRecord] = []
        self._by_key: dict[str, OutboxRecord] = {}

    def add(self, envelope: EventEnvelope, now: datetime | None = None) -> OutboxRecord:
        """登记一条事件；同幂等键且内容一致时返回已有记录（重复提交无害）。"""
        existing = self._by_key.get(envelope.dedupe_key)
        if existing is not None:
            if existing.envelope.event_id != envelope.event_id and existing.envelope.to_dict()["payload"] != (
                envelope.to_dict()["payload"]
            ):
                raise DuplicateEventError(
                    f"dedupe key {envelope.dedupe_key} already used by event {existing.envelope.event_id}"
                )
            return existing
        record = OutboxRecord(envelope=envelope, next_attempt_at=now or utcnow())
        self.records.append(record)
        self._by_key[envelope.dedupe_key] = record
        return record

    def pending(self, now: datetime | None = None) -> list[OutboxRecord]:
        moment = now or utcnow()
        return [record for record in self.records if record.pending and record.next_attempt_at <= moment]

    def publish_pending(self, publisher: Publisher, now: datetime | None = None) -> RelayReport:
        """投递所有到期记录。业务侧只能在本地事务提交之后调用。"""
        moment = now or utcnow()
        published = failed = dead = 0
        for record in list(self.pending(moment)):
            try:
                publisher(record.envelope)
            except Exception as error:  # noqa: BLE001 - 任何发布失败都只能重试或进死信
                failed += 1
                if self._record_failure(record, error, moment):
                    dead += 1
                continue
            self.mark_published(record, moment)
            published += 1
        return RelayReport(published=published, failed=failed, dead_lettered=dead)

    def mark_published(self, record: OutboxRecord, now: datetime | None = None) -> None:
        if record.published_at is not None:
            raise ValueError("outbox record already published")
        record.published_at = now or utcnow()

    def _record_failure(self, record: OutboxRecord, error: Exception, now: datetime) -> bool:
        record.attempts += 1
        record.last_error = f"{type(error).__name__}: {error}"[:500]
        if record.attempts >= self.retry.max_attempts:
            self._move_to_dead_letter(record)
            return True
        record.next_attempt_at = now + timedelta(seconds=self.retry.delay(record.attempts))
        return False

    def _move_to_dead_letter(self, record: OutboxRecord) -> None:
        self.records = [item for item in self.records if item is not record]
        self.dead_letters.append(record)

    def uncommitted(self) -> list[EventEnvelope]:
        """尚未发布的业务事件，用于断言「先提交事务，再发消息」。"""
        return [record.envelope for record in self.records if record.pending]


class IdempotencyStore:
    """消费端去重表的最小实现。

    生产实现落在 PostgreSQL：``(tenant_id, dedupe_key)`` 唯一约束 + 处理状态。
    这里保留同样的两个动作：先 ``claim``，处理成功后才 ``commit``；如果处理
    崩溃，``claim`` 仍然存在，重投时能看到 ``in_progress`` 并走补偿而不是重放。
    """

    def __init__(self, ttl_seconds: int = 7 * 24 * 3600) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.ttl_seconds = ttl_seconds
        self._seen: dict[str, tuple[str, datetime]] = {}

    def claim(self, key: str, now: datetime | None = None) -> bool:
        """首次见到返回 True；重复投递返回 False。"""
        moment = now or utcnow()
        self._prune(moment)
        state = self._seen.get(key)
        if state is not None and state[0] != "failed":
            return False
        self._seen[key] = ("in_progress", moment)
        return True

    def commit(self, key: str, now: datetime | None = None) -> None:
        if key not in self._seen:
            raise KeyError(f"key {key} was never claimed")
        self._seen[key] = ("done", now or utcnow())

    def fail(self, key: str) -> None:
        """标记失败并允许重试——失败不是重复，不能直接丢弃消息。"""
        if key in self._seen:
            self._seen[key] = ("failed", self._seen[key][1])

    def _prune(self, now: datetime) -> None:
        expired = [key for key, (_, seen) in self._seen.items()
                   if (now - seen).total_seconds() > self.ttl_seconds]
        for key in expired:
            self._seen.pop(key, None)


def consumer_guard(store: IdempotencyStore, envelopes: Iterable[EventEnvelope]) -> list[EventEnvelope]:
    """过滤已处理事件，返回本轮真正需要处理的事件。"""
    return [envelope for envelope in envelopes if store.claim(envelope.dedupe_key)]

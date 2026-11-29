"""IPX Connect 的连接器 SDK（文档 §3.2）。

最关键的一条约束：**Cursor 必须在变更被可靠持久化之后才能推进**。

很多连接器把「拉到一页」当成「已经同步」，于是进程崩溃时游标已经前移、
变更永久丢失。这里把两个水位分开记录：

* ``received_sequence``：这一轮从数据源读到的最大序号；
* ``persisted_sequence``：确认写入存储的最大序号。

``commit`` 只要发现前者大于后者就直接抛错。重试策略与权限映射也放在这里，
避免每个连接器各写一套。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping, Protocol

from ..event_core.envelope import utcnow

CHANGE_KINDS = frozenset({"upsert", "delete"})
#: 外部系统的权限名到 IPX 动作的映射；未识别的一律降级为只读。
EXTERNAL_ACTIONS = {
    "read": "read", "view": "read", "download": "read", "preview": "read",
    "write": "write", "edit": "update", "update": "update", "upload": "create",
    "delete": "delete", "manage": "admin", "admin": "admin", "owner": "admin",
}


class CursorAheadOfPersistence(RuntimeError):
    """游标推进快于持久化——继续提交会丢变更。"""


class RetryableSyncError(RuntimeError):
    """可重试的同步错误（限流、5xx、网络抖动）。"""


@dataclass(frozen=True, slots=True)
class Resource:
    kind: str
    external_id: str
    name: str = ""
    uri: str = ""
    mime_type: str = ""
    updated_at: datetime | None = None
    checksum: str = ""
    parent_id: str | None = None
    acl_subjects: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.kind or not self.external_id:
            raise ValueError("resource requires kind and external_id")
        if self.updated_at is not None and self.updated_at.tzinfo is None:
            raise ValueError("updated_at must be timezone-aware")


@dataclass(frozen=True, slots=True)
class ChangeEvent:
    kind: str
    resource: Resource
    sequence: int

    def __post_init__(self) -> None:
        if self.kind not in CHANGE_KINDS:
            raise ValueError(f"unsupported change kind: {self.kind}")
        if self.sequence < 1:
            raise ValueError("sequence starts at 1")


@dataclass(frozen=True, slots=True)
class Cursor:
    """不透明游标，只有数据源能解释它的内容。"""

    value: str
    issued_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        if not self.value:
            raise ValueError("cursor value must not be empty")


@dataclass(frozen=True, slots=True)
class Checkpoint:
    cursor: Cursor | None = None
    persisted_sequence: int = 0
    updated_at: datetime | None = None


class CheckpointStore(Protocol):
    def load(self, stream: str) -> Checkpoint: ...

    def save(self, stream: str, cursor: Cursor, persisted_sequence: int) -> Checkpoint: ...


class InMemoryCheckpointStore:
    def __init__(self, initial: Mapping[str, Checkpoint] | None = None) -> None:
        self._data: dict[str, Checkpoint] = dict(initial or {})

    def load(self, stream: str) -> Checkpoint:
        return self._data.get(stream, Checkpoint())

    def save(self, stream: str, cursor: Cursor, persisted_sequence: int) -> Checkpoint:
        checkpoint = Checkpoint(cursor=cursor, persisted_sequence=persisted_sequence, updated_at=utcnow())
        self._data[stream] = checkpoint
        return checkpoint


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 5
    base_delay: float = 0.5
    max_delay: float = 30.0
    multiplier: float = 2.0

    def delay(self, attempt: int) -> float:
        if attempt < 1:
            raise ValueError("attempt starts at 1")
        return min(self.max_delay, self.base_delay * self.multiplier ** (attempt - 1))


class SyncSink(Protocol):
    """持久化端。只有它返回成功，``SyncSession`` 才会推进持久化水位。"""

    def persist(self, event: ChangeEvent) -> None: ...


class SyncSession:
    """一页一提交的同步会话。

    ``apply`` 逐条落盘，``commit`` 才写游标——顺序不可颠倒。
    """

    def __init__(self, stream: str, store: CheckpointStore, sink: SyncSink,
                 retry: RetryPolicy | None = None, sleep: Callable[[float], None] | None = None) -> None:
        self.stream = stream
        self.store = store
        self.sink = sink
        self.retry = retry or RetryPolicy()
        self.sleep = sleep or (lambda _seconds: None)
        checkpoint = store.load(stream)
        self.persisted_sequence = checkpoint.persisted_sequence
        self.received_sequence = checkpoint.persisted_sequence
        self.cursor = checkpoint.cursor
        self.applied = 0
        self.skipped = 0

    def apply(self, events: Iterable[ChangeEvent]) -> int:
        fresh = 0
        for event in events:
            if event.sequence <= self.persisted_sequence:
                self.skipped += 1
                continue
            self.received_sequence = max(self.received_sequence, event.sequence)
            self._persist_with_retry(event)
            self.persisted_sequence = max(self.persisted_sequence, event.sequence)
            fresh += 1
        self.applied += fresh
        return fresh

    def commit(self, cursor: Cursor) -> Checkpoint:
        if self.persisted_sequence < self.received_sequence:
            raise CursorAheadOfPersistence(
                f"stream {self.stream}: persisted {self.persisted_sequence} < received {self.received_sequence}"
            )
        if self.cursor is not None and self.cursor.value == cursor.value:
            return self.store.load(self.stream)
        self.cursor = cursor
        return self.store.save(self.stream, cursor, self.persisted_sequence)

    def run(self, pages: Iterable[tuple[Iterable[ChangeEvent], Cursor]]) -> Checkpoint:
        checkpoint = Checkpoint(cursor=self.cursor, persisted_sequence=self.persisted_sequence)
        for events, cursor in pages:
            self.apply(events)
            checkpoint = self.commit(cursor)
        return checkpoint

    def _persist_with_retry(self, event: ChangeEvent) -> None:
        last_error: Exception | None = None
        for attempt in range(1, self.retry.max_attempts + 1):
            try:
                self.sink.persist(event)
                return
            except (RetryableSyncError, ConnectionError, TimeoutError) as error:
                last_error = error
                if attempt == self.retry.max_attempts:
                    break
                self.sleep(self.retry.delay(attempt))
        raise RuntimeError(
            f"failed to persist {event.resource.kind}:{event.resource.external_id} "
            f"after {self.retry.max_attempts} attempts"
        ) from last_error


def map_permissions(external: Mapping[str, Iterable[str]], *, resource_kind: str = "document") -> dict[str, frozenset[str]]:
    """把数据源侧的权限名翻译成 IPX 权限，未知动作按只读处理。"""
    mapped: dict[str, frozenset[str]] = {}
    for subject, actions in external.items():
        permissions = {f"{resource_kind}:{EXTERNAL_ACTIONS.get(str(action).lower(), 'read')}" for action in actions}
        mapped[subject] = frozenset(permissions)
    return mapped

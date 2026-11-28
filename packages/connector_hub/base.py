"""Connector 与 Sink 协议，以及同步状态存储。

参考 Airbyte 的 Stream/Cursor 与 Singer 的 state/bookmark，但保持最小：
连接器只负责「列出资源 + 读内容 + 给权限」，版本比较、删除判定、检查点
由同步引擎统一处理，避免每个连接器各写一套。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Protocol

from packages.connector_hub.models import (
    AclEntry,
    Change,
    DiscoveryResult,
    SourceResource,
    SyncState,
)


class Connector(Protocol):
    kind: str

    def validate(self) -> None: ...

    def discover(self, state: SyncState) -> DiscoveryResult: ...

    def read(self, resource: SourceResource) -> bytes: ...

    def acl(self, resource: SourceResource) -> list[AclEntry]: ...


class Sink(Protocol):
    """接收变更；必须按 (data_source_id, external_id) 幂等。"""

    def apply(self, change: Change) -> None: ...

    def delete(self, change: Change) -> None: ...


class StateStore(Protocol):
    def load(self) -> SyncState: ...

    def save(self, state: SyncState) -> None: ...


class InMemoryStateStore:
    def __init__(self, state: SyncState | None = None) -> None:
        self.state = state or SyncState()

    def load(self) -> SyncState:
        return SyncState.from_dict(self.state.to_dict())

    def save(self, state: SyncState) -> None:
        self.state = SyncState.from_dict(state.to_dict())


class FileStateStore:
    """开发/单机运行用；写入采用临时文件 + rename，避免半截 JSON。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> SyncState:
        if not self.path.exists():
            return SyncState()
        return SyncState.from_dict(json.loads(self.path.read_text(encoding="utf-8")))

    def save(self, state: SyncState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=str(self.path.parent), prefix=".state-", suffix=".json")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(state.to_dict(), stream, ensure_ascii=False)
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

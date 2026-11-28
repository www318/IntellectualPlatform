"""Connector Hub 数据模型。

术语对齐 Airbyte/Singer，但字段与语义由 IPX 定义：

- ``SourceResource``：源系统里的一个可同步对象（文件、页面、记录）；
- ``SyncState``：一次同步后要持久化的游标 + 每个资源的版本/校验和；
- ``Change``：发现阶段算出的新增/修改/删除，交给 Sink 落库；
- ``AclEntry``：源系统权限，映射为目标知识库的读权限。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class SyncMode(str, Enum):
    FULL = "full"
    INCREMENTAL = "incremental"


class ChangeType(str, Enum):
    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"


class ConnectorError(RuntimeError):
    """连接器配置或远端调用失败。"""


class UnsupportedContent(ConnectorError):
    """资源类型无法进入当前文档处理链路（例如二进制可执行文件）。"""


@dataclass(frozen=True)
class AclEntry:
    subject_type: str  # user | group
    subject_id: str
    permission: str = "read"

    def __post_init__(self) -> None:
        if self.subject_type not in {"user", "group"}:
            raise ValueError(f"unsupported subject type: {self.subject_type}")
        if not self.subject_id.strip():
            raise ValueError("acl subject_id is required")
        if self.permission not in {"read", "write", "admin"}:
            raise ValueError(f"unsupported permission: {self.permission}")

    def to_dict(self) -> dict[str, str]:
        return {"subject_type": self.subject_type, "subject_id": self.subject_id, "permission": self.permission}

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "AclEntry":
        return cls(
            subject_type=str(payload.get("subject_type", "group")),
            subject_id=str(payload.get("subject_id", "")),
            permission=str(payload.get("permission", "read")),
        )


def normalize_acl(entries: list[AclEntry], user_map: dict[str, str] | None = None, group_map: dict[str, str] | None = None) -> list[AclEntry]:
    """按配置映射源用户/组，并去重；未映射的条目原样保留。"""
    user_map = user_map or {}
    group_map = group_map or {}
    seen: set[tuple[str, str, str]] = set()
    mapped: list[AclEntry] = []
    for entry in entries:
        subject_id = (user_map if entry.subject_type == "user" else group_map).get(entry.subject_id, entry.subject_id)
        key = (entry.subject_type, subject_id, entry.permission)
        if key in seen:
            continue
        seen.add(key)
        mapped.append(AclEntry(entry.subject_type, subject_id, entry.permission))
    return mapped


@dataclass
class SourceResource:
    external_id: str
    name: str
    uri: str = ""
    media_type: str = "application/octet-stream"
    size: int = 0
    modified_at: str = ""
    checksum: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.external_id.strip():
            raise ValueError("external_id is required")

    @property
    def version(self) -> str:
        """快速比较用的版本串；没有 mtime 时退回 checksum/size。"""
        if self.modified_at:
            return f"{self.modified_at}:{self.size}"
        return self.checksum or str(self.size)


@dataclass
class ResourceState:
    checksum: str
    version: str = ""
    size: int = 0
    modified_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"checksum": self.checksum, "version": self.version, "size": self.size, "modified_at": self.modified_at}

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ResourceState":
        return cls(
            checksum=str(payload.get("checksum", "")),
            version=str(payload.get("version", "")),
            size=int(payload.get("size", 0)),
            modified_at=str(payload.get("modified_at", "")),
        )


@dataclass
class SyncState:
    cursor: str = ""
    resources: dict[str, ResourceState] = field(default_factory=dict)
    last_sync_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "cursor": self.cursor,
            "resources": {key: value.to_dict() for key, value in self.resources.items()},
            "last_sync_at": self.last_sync_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> "SyncState":
        payload = payload or {}
        return cls(
            cursor=str(payload.get("cursor", "")),
            resources={
                str(key): ResourceState.from_dict(value)
                for key, value in (payload.get("resources") or {}).items()
                if isinstance(value, dict)
            },
            last_sync_at=str(payload.get("last_sync_at", "")),
        )


@dataclass
class DiscoveryResult:
    resources: list[SourceResource]
    cursor: str = ""
    #: 只有完整列举才能安全判断删除；增量 API 必须返回 False。
    complete: bool = True


@dataclass
class Change:
    type: ChangeType
    resource: SourceResource
    checksum: str = ""
    content: bytes | None = None
    acl: list[AclEntry] = field(default_factory=list)
    previous_checksum: str = ""


@dataclass
class SyncReport:
    data_source_id: str = ""
    discovered: int = 0
    added: int = 0
    modified: int = 0
    deleted: int = 0
    skipped: int = 0
    failed: int = 0
    duration_ms: int = 0
    errors: list[str] = field(default_factory=list)
    state: SyncState = field(default_factory=SyncState)

    def to_dict(self) -> dict[str, Any]:
        return {
            "data_source_id": self.data_source_id,
            "discovered": self.discovered,
            "added": self.added,
            "modified": self.modified,
            "deleted": self.deleted,
            "skipped": self.skipped,
            "failed": self.failed,
            "duration_ms": self.duration_ms,
            "errors": self.errors,
        }


def content_checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()

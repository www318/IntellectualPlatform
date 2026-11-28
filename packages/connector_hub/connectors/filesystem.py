"""本地目录 / NAS 挂载点连接器。

借鉴 rclone 的「先比 size+mtime、再比内容哈希」两段式判断，以及 Airbyte 的
全量列举语义；不调用 rclone，也不支持云盘协议（由后续连接器实现）。
"""
from __future__ import annotations

import fnmatch
import mimetypes
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from packages.connector_hub.models import AclEntry, ConnectorError, DiscoveryResult, SourceResource, SyncState


@dataclass
class FilesystemConfig:
    root: str
    include: tuple[str, ...] = ("*",)
    exclude: tuple[str, ...] = ()
    max_bytes: int = 20 * 1024 * 1024
    follow_symlinks: bool = False
    default_users: tuple[str, ...] = ()
    default_groups: tuple[str, ...] = ()
    metadata: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict) -> "FilesystemConfig":
        if not isinstance(payload, dict):
            raise ConnectorError("filesystem config must be an object")
        root = str(payload.get("root") or "").strip()
        if not root:
            raise ConnectorError("filesystem connector requires config.root")
        try:
            max_bytes = max(1, int(payload.get("max_bytes", 20 * 1024 * 1024)))
        except (TypeError, ValueError) as error:
            raise ConnectorError("config.max_bytes must be an integer") from error
        return cls(
            root=root,
            include=tuple(payload.get("include") or ("*",)),
            exclude=tuple(payload.get("exclude") or ()),
            max_bytes=max_bytes,
            follow_symlinks=bool(payload.get("follow_symlinks", False)),
            default_users=tuple(payload.get("default_users") or ()),
            default_groups=tuple(payload.get("default_groups") or ()),
            metadata=dict(payload.get("metadata") or {}),
        )


def _matches(relative: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(relative, pattern) for pattern in patterns)


class FilesystemConnector:
    kind = "filesystem"

    def __init__(self, config: dict) -> None:
        self.config = FilesystemConfig.from_dict(config)
        self.root = Path(self.config.root).expanduser().resolve()

    def validate(self) -> None:
        if not self.root.exists():
            raise ConnectorError(f"filesystem root does not exist: {self.root}")
        if not self.root.is_dir():
            raise ConnectorError(f"filesystem root is not a directory: {self.root}")
        if not os.access(self.root, os.R_OK):
            raise ConnectorError(f"filesystem root is not readable: {self.root}")

    def discover(self, state: SyncState) -> DiscoveryResult:
        resources: list[SourceResource] = []
        for current, directories, files in os.walk(
            self.root, followlinks=self.config.follow_symlinks,
        ):
            directories[:] = sorted(
                name for name in directories
                if not name.startswith(".") and not _matches(name, self.config.exclude)
            )
            for name in sorted(files):
                if name.startswith("."):
                    continue
                path = Path(current) / name
                relative = path.relative_to(self.root).as_posix()
                if not _matches(relative, self.config.include) or _matches(relative, self.config.exclude):
                    continue
                if path.is_symlink() and not self.config.follow_symlinks:
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if not path.is_file():
                    continue
                resources.append(SourceResource(
                    external_id=relative,
                    name=name,
                    uri=path.as_uri(),
                    media_type=self._media_type(name),
                    size=stat.st_size,
                    modified_at=datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
                    metadata={"directory": str(path.parent.relative_to(self.root))},
                ))
        return DiscoveryResult(resources=resources, cursor="", complete=True)

    def read(self, resource: SourceResource) -> bytes:
        path = (self.root / resource.external_id).resolve()
        try:
            path.relative_to(self.root)
        except ValueError as error:
            raise ConnectorError(f"resource escapes the configured root: {resource.external_id}") from error
        if not path.is_file():
            raise ConnectorError(f"file no longer exists: {resource.external_id}")
        size = path.stat().st_size
        if size > self.config.max_bytes:
            raise ConnectorError(f"file exceeds {self.config.max_bytes} bytes: {resource.external_id}")
        return path.read_bytes()

    def acl(self, resource: SourceResource) -> list[AclEntry]:
        return normalize_default_acl(self.config)

    @staticmethod
    def _media_type(name: str) -> str:
        guessed, _ = mimetypes.guess_type(name)
        if name.lower().endswith(".md"):
            return "text/markdown"
        return guessed or "application/octet-stream"


def normalize_default_acl(config: FilesystemConfig) -> list[AclEntry]:
    entries = [AclEntry("user", user) for user in config.default_users]
    entries.extend(AclEntry("group", group) for group in config.default_groups)
    return entries

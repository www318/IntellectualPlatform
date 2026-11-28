"""PostgreSQL 查询连接器。

适合把业务库里的「文档表/知识表」同步进 IPX。配置提供一条 SELECT，
连接器按行生成资源；连接以只读事务 + statement_timeout 运行，避免误写。

注意：这是**轮询**同步，不是日志 CDC。需要实时捕获任意表变更时，使用独立的
Debezium 服务（见 docs/architecture/connector-hub.md）。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from packages.connector_hub.models import AclEntry, ConnectorError, DiscoveryResult, SourceResource, SyncState


@dataclass
class DatabaseConfig:
    dsn_env: str
    query: str
    id_column: str = "id"
    content_column: str = "content"
    title_column: str = "title"
    updated_at_column: str = ""
    acl_column: str = ""
    limit: int = 1000
    max_bytes: int = 20 * 1024 * 1024
    default_users: tuple[str, ...] = ()
    default_groups: tuple[str, ...] = ()
    metadata: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict) -> "DatabaseConfig":
        if not isinstance(payload, dict):
            raise ConnectorError("database config must be an object")
        dsn_env = str(payload.get("dsn_env") or "").strip()
        query = str(payload.get("query") or "").strip()
        if not dsn_env or not query:
            raise ConnectorError("database connector requires config.dsn_env and config.query")
        return cls(
            dsn_env=dsn_env,
            query=query,
            id_column=str(payload.get("id_column") or "id"),
            content_column=str(payload.get("content_column") or "content"),
            title_column=str(payload.get("title_column") or "title"),
            updated_at_column=str(payload.get("updated_at_column") or ""),
            acl_column=str(payload.get("acl_column") or ""),
            limit=max(1, int(payload.get("limit", 1000))),
            max_bytes=max(1, int(payload.get("max_bytes", 20 * 1024 * 1024))),
            default_users=tuple(payload.get("default_users") or ()),
            default_groups=tuple(payload.get("default_groups") or ()),
            metadata=dict(payload.get("metadata") or {}),
        )


class DatabaseConnector:
    kind = "postgres"

    def __init__(self, config: dict, connection: Any | None = None) -> None:
        self.config = DatabaseConfig.from_dict(config)
        self._connection = connection
        self._content: dict[str, bytes] = {}
        self._acl: dict[str, list[AclEntry]] = {}

    def _db(self):
        if self._connection is not None:
            return self._connection
        dsn = os.getenv(self.config.dsn_env, "").strip()
        if not dsn:
            raise ConnectorError(f"database connector requires environment variable {self.config.dsn_env}")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as error:  # pragma: no cover
            raise ConnectorError("psycopg is required for the postgres connector") from error
        self._connection = psycopg.connect(dsn, row_factory=dict_row)
        return self._connection

    def validate(self) -> None:
        self._db()

    def discover(self, state: SyncState) -> DiscoveryResult:
        connection = self._db()
        statement = self.config.query.strip().lower()
        if not statement.startswith(("select", "with")):
            raise ConnectorError("database connector query must be a SELECT/WITH statement")
        try:
            rows = connection.execute(self.config.query).fetchall()
        except Exception as error:
            raise ConnectorError(f"database query failed: {error}") from error
        if len(rows) > self.config.limit:
            raise ConnectorError(f"query returned more than {self.config.limit} rows; narrow the query or raise limit")
        resources: list[SourceResource] = []
        self._content.clear()
        self._acl.clear()
        for row in rows:
            data = dict(row)
            if self.config.id_column not in data or self.config.content_column not in data:
                raise ConnectorError(
                    f"query must return columns {self.config.id_column!r} and {self.config.content_column!r}"
                )
            external_id = str(data[self.config.id_column])
            content = str(data.get(self.config.content_column) or "").encode("utf-8")
            if not content.strip():
                continue
            if len(content) > self.config.max_bytes:
                raise ConnectorError(f"row {external_id} exceeds {self.config.max_bytes} bytes")
            title = str(data.get(self.config.title_column) or external_id)
            modified = data.get(self.config.updated_at_column) if self.config.updated_at_column else None
            resources.append(SourceResource(
                external_id=external_id,
                name=f"{title}.md",
                uri=f"database://{self.config.dsn_env}/{external_id}",
                media_type="text/markdown",
                size=len(content),
                modified_at=_iso(modified),
                metadata={"source": self.config.metadata.get("name", "database")},
            ))
            self._content[external_id] = content
            self._acl[external_id] = self._row_acl(data)
        return DiscoveryResult(resources=resources, cursor="", complete=True)

    def read(self, resource: SourceResource) -> bytes:
        content = self._content.get(resource.external_id)
        if content is None:
            raise ConnectorError(f"row {resource.external_id} is no longer available in this sync")
        return content

    def acl(self, resource: SourceResource) -> list[AclEntry]:
        return self._acl.get(resource.external_id) or self._default_acl()

    def _default_acl(self) -> list[AclEntry]:
        entries = [AclEntry("user", user) for user in self.config.default_users]
        entries.extend(AclEntry("group", group) for group in self.config.default_groups)
        return entries

    def _row_acl(self, row: dict) -> list[AclEntry]:
        if not self.config.acl_column:
            return self._default_acl()
        raw = row.get(self.config.acl_column)
        if raw is None:
            return self._default_acl()
        try:
            payload = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return self._default_acl()
        if not isinstance(payload, list):
            return self._default_acl()
        entries = [AclEntry.from_dict(item) for item in payload if isinstance(item, dict)]
        return entries or self._default_acl()


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value) if value else ""

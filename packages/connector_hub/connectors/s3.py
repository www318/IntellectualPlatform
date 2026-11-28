"""S3 / 兼容对象存储连接器。

适用于 AWS S3、RustFS、MinIO 等 S3 API。凭证通过环境变量名引用，配置里不保存
secret；列举使用分页接口，删除依靠完整列举后的状态差分。
"""
from __future__ import annotations

import fnmatch
import mimetypes
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from packages.connector_hub.models import AclEntry, ConnectorError, DiscoveryResult, SourceResource, SyncState


@dataclass
class S3Config:
    bucket: str
    prefix: str = ""
    region: str = ""
    endpoint_url: str = ""
    access_key_env: str = ""
    secret_key_env: str = ""
    include: tuple[str, ...] = ("*",)
    exclude: tuple[str, ...] = ()
    max_bytes: int = 20 * 1024 * 1024
    default_users: tuple[str, ...] = ()
    default_groups: tuple[str, ...] = ()
    metadata: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict) -> "S3Config":
        if not isinstance(payload, dict):
            raise ConnectorError("s3 config must be an object")
        bucket = str(payload.get("bucket") or "").strip()
        if not bucket:
            raise ConnectorError("s3 connector requires config.bucket")
        return cls(
            bucket=bucket,
            prefix=str(payload.get("prefix") or "").strip("/"),
            region=str(payload.get("region") or ""),
            endpoint_url=str(payload.get("endpoint_url") or ""),
            access_key_env=str(payload.get("access_key_env") or ""),
            secret_key_env=str(payload.get("secret_key_env") or ""),
            include=tuple(payload.get("include") or ("*",)),
            exclude=tuple(payload.get("exclude") or ()),
            max_bytes=max(1, int(payload.get("max_bytes", 20 * 1024 * 1024))),
            default_users=tuple(payload.get("default_users") or ()),
            default_groups=tuple(payload.get("default_groups") or ()),
            metadata=dict(payload.get("metadata") or {}),
        )


def _matches(relative: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(relative, pattern) for pattern in patterns)


class S3Connector:
    kind = "s3"

    def __init__(self, config: dict, client: Any | None = None) -> None:
        self.config = S3Config.from_dict(config)
        self._client = client
        self._prefix = f"{self.config.prefix}/" if self.config.prefix else ""

    def _s3(self):
        if self._client is not None:
            return self._client
        try:
            import boto3
        except ImportError as error:  # pragma: no cover
            raise ConnectorError("boto3 is required for the s3 connector") from error
        options: dict[str, Any] = {}
        if self.config.region:
            options["region_name"] = self.config.region
        if self.config.endpoint_url:
            options["endpoint_url"] = self.config.endpoint_url
        access_key = os.getenv(self.config.access_key_env, "") if self.config.access_key_env else ""
        secret_key = os.getenv(self.config.secret_key_env, "") if self.config.secret_key_env else ""
        if access_key and secret_key:
            options["aws_access_key_id"] = access_key
            options["aws_secret_access_key"] = secret_key
        self._client = boto3.client("s3", **options)
        return self._client

    def validate(self) -> None:
        self._s3()

    def discover(self, state: SyncState) -> DiscoveryResult:
        client = self._s3()
        resources: list[SourceResource] = []
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.config.bucket, Prefix=self._prefix):
            for item in page.get("Contents") or []:
                key = str(item.get("Key") or "")
                if not key or key.endswith("/"):
                    continue
                relative = key[len(self._prefix):] if self._prefix and key.startswith(self._prefix) else key
                if not _matches(relative, self.config.include) or _matches(relative, self.config.exclude):
                    continue
                modified = item.get("LastModified")
                resources.append(SourceResource(
                    external_id=key,
                    name=key.rsplit("/", 1)[-1],
                    uri=f"s3://{self.config.bucket}/{key}",
                    media_type=_media_type(key),
                    size=int(item.get("Size") or 0),
                    modified_at=modified.astimezone(UTC).isoformat() if isinstance(modified, datetime) else "",
                    metadata={"bucket": self.config.bucket},
                ))
        return DiscoveryResult(resources=resources, cursor="", complete=True)

    def read(self, resource: SourceResource) -> bytes:
        client = self._s3()
        try:
            response = client.get_object(Bucket=self.config.bucket, Key=resource.external_id)
            body = response["Body"].read(self.config.max_bytes + 1)
        except Exception as error:
            raise ConnectorError(f"could not read s3://{self.config.bucket}/{resource.external_id}: {error}") from error
        if len(body) > self.config.max_bytes:
            raise ConnectorError(f"object exceeds {self.config.max_bytes} bytes: {resource.external_id}")
        return body

    def acl(self, resource: SourceResource) -> list[AclEntry]:
        entries = [AclEntry("user", user) for user in self.config.default_users]
        entries.extend(AclEntry("group", group) for group in self.config.default_groups)
        return entries


def _media_type(key: str) -> str:
    if key.lower().endswith(".md"):
        return "text/markdown"
    guessed, _ = mimetypes.guess_type(key)
    return guessed or "application/octet-stream"

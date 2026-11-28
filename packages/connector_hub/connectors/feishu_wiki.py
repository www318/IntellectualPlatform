"""飞书 Wiki / 云文档连接器。

通过 tenant_access_token 读取 Wiki 空间的节点列表，再把 docx 文档的
``raw_content`` 作为 Markdown 同步进知识库。表格（sheet/bitable）不在本连接器
范围内，遇到会跳过并留待后续结构化连接器。

凭证只从环境变量读取：配置里写 ``app_id_env`` / ``app_secret_env`` 的变量名。
"""
from __future__ import annotations

import fnmatch
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from packages.connector_hub.models import (
    AclEntry,
    ConnectorError,
    DiscoveryResult,
    SourceResource,
    SyncState,
    normalize_acl,
)

logger = logging.getLogger("ipx.connector.feishu")
SUPPORTED_OBJECT_TYPES = {"docx"}


@dataclass
class FeishuWikiConfig:
    space_id: str
    app_id_env: str = "FEISHU_APP_ID"
    app_secret_env: str = "FEISHU_APP_SECRET"
    base_url: str = "https://open.feishu.cn"
    include: tuple[str, ...] = ("*",)
    exclude: tuple[str, ...] = ()
    max_bytes: int = 20 * 1024 * 1024
    default_users: tuple[str, ...] = ()
    default_groups: tuple[str, ...] = ()
    sync_permissions: bool = False
    permission_type: str = "docx"
    user_map: dict[str, str] = field(default_factory=dict)
    group_map: dict[str, str] = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict) -> "FeishuWikiConfig":
        if not isinstance(payload, dict):
            raise ConnectorError("feishu_wiki config must be an object")
        space_id = str(payload.get("space_id") or "").strip()
        if not space_id:
            raise ConnectorError("feishu_wiki connector requires config.space_id")
        return cls(
            space_id=space_id,
            app_id_env=str(payload.get("app_id_env") or "FEISHU_APP_ID"),
            app_secret_env=str(payload.get("app_secret_env") or "FEISHU_APP_SECRET"),
            base_url=str(payload.get("base_url") or "https://open.feishu.cn").rstrip("/"),
            include=tuple(payload.get("include") or ("*",)),
            exclude=tuple(payload.get("exclude") or ()),
            max_bytes=max(1, int(payload.get("max_bytes", 20 * 1024 * 1024))),
            default_users=tuple(payload.get("default_users") or ()),
            default_groups=tuple(payload.get("default_groups") or ()),
            sync_permissions=bool(payload.get("sync_permissions", False)),
            permission_type=str(payload.get("permission_type") or "docx"),
            user_map={str(key): str(value) for key, value in (payload.get("user_map") or {}).items()},
            group_map={str(key): str(value) for key, value in (payload.get("group_map") or {}).items()},
            metadata=dict(payload.get("metadata") or {}),
        )


def _matches(relative: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(relative, pattern) for pattern in patterns)


class FeishuWikiConnector:
    kind = "feishu_wiki"

    def __init__(self, config: dict, client: httpx.Client | None = None) -> None:
        self.config = FeishuWikiConfig.from_dict(config)
        self._client = client
        self._token = ""
        self._token_expiry = 0.0

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=20.0, follow_redirects=True)
        return self._client

    def validate(self) -> None:
        self._tenant_token()

    def _tenant_token(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        app_id = os.getenv(self.config.app_id_env, "").strip()
        app_secret = os.getenv(self.config.app_secret_env, "").strip()
        if not app_id or not app_secret:
            raise ConnectorError(
                f"feishu_wiki requires environment variables {self.config.app_id_env} and {self.config.app_secret_env}"
            )
        response = self._http().post(
            f"{self.config.base_url}/open-apis/auth/v3/tenant_access_token/internal",
            json={"app_id": app_id, "app_secret": app_secret},
        )
        payload = _payload(response, "tenant access token")
        token = payload.get("tenant_access_token")
        if not token:
            raise ConnectorError("feishu did not return a tenant access token")
        self._token = str(token)
        self._token_expiry = time.time() + int(payload.get("expire") or 7200)
        return self._token

    def _get(self, path: str, params: dict | None = None) -> dict:
        token = self._tenant_token()
        response = self._http().get(
            f"{self.config.base_url}{path}",
            params=params or {},
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status_code == 401:
            self._token = ""
            token = self._tenant_token()
            response = self._http().get(
                f"{self.config.base_url}{path}",
                params=params or {},
                headers={"Authorization": f"Bearer {token}"},
            )
        return _payload(response, path)

    def discover(self, state: SyncState) -> DiscoveryResult:
        resources: list[SourceResource] = []
        page_token = ""
        while True:
            params = {"page_size": 50}
            if page_token:
                params["page_token"] = page_token
            payload = self._get(f"/open-apis/wiki/v2/spaces/{self.config.space_id}/nodes", params)
            data = payload.get("data") or {}
            for node in data.get("items") or []:
                obj_type = str(node.get("obj_type") or "")
                title = str(node.get("title") or "").strip()
                obj_token = str(node.get("obj_token") or "")
                if obj_type not in SUPPORTED_OBJECT_TYPES or not obj_token:
                    continue
                name = f"{title}.md" if title else f"{obj_token}.md"
                if not _matches(name, self.config.include) or _matches(name, self.config.exclude):
                    continue
                edit_time = str(node.get("obj_edit_time") or "")
                resources.append(SourceResource(
                    external_id=obj_token,
                    name=name,
                    uri=f"https://feishu.cn/wiki/{node.get('node_token') or obj_token}",
                    media_type="text/markdown",
                    size=0,
                    modified_at=_iso_time(edit_time),
                    checksum=edit_time,
                    metadata={
                        "node_token": str(node.get("node_token") or ""),
                        "space_id": self.config.space_id,
                        "object_type": obj_type,
                    },
                ))
            page_token = str(data.get("page_token") or "")
            if not data.get("has_more") or not page_token:
                break
        return DiscoveryResult(resources=resources, cursor="", complete=True)

    def read(self, resource: SourceResource) -> bytes:
        payload = self._get(f"/open-apis/docx/v1/documents/{resource.external_id}/raw_content")
        content = str((payload.get("data") or {}).get("content") or "").encode("utf-8")
        if not content.strip():
            raise ConnectorError(f"feishu document has no content: {resource.external_id}")
        if len(content) > self.config.max_bytes:
            raise ConnectorError(f"feishu document exceeds {self.config.max_bytes} bytes: {resource.external_id}")
        return content

    def acl(self, resource: SourceResource) -> list[AclEntry]:
        entries = [AclEntry("user", user) for user in self.config.default_users]
        entries.extend(AclEntry("group", group) for group in self.config.default_groups)
        if not self.config.sync_permissions:
            return normalize_acl(entries)
        try:
            entries.extend(self._permission_entries(resource))
        except Exception as error:
            logger.warning("feishu permission sync failed for %s; using default acl: %s", resource.external_id, error)
        if not entries:
            # 开了权限同步但没有任何映射时 fail closed，不能把文档变成公开。
            entries.append(AclEntry("group", "__unmapped__"))
        return normalize_acl(entries)

    def _permission_entries(self, resource: SourceResource) -> list[AclEntry]:
        entries: list[AclEntry] = []
        page_token = ""
        while True:
            params = {"type": self.config.permission_type, "page_size": 100}
            if page_token:
                params["page_token"] = page_token
            payload = self._get(
                f"/open-apis/drive/v1/permissions/{resource.external_id}/members", params,
            )
            data = payload.get("data") or {}
            for member in data.get("items") or []:
                member_type = str(member.get("member_type") or "")
                member_id = str(member.get("member_id") or "")
                if member_type in {"user", "openid"}:
                    mapped = self.config.user_map.get(member_id)
                    if mapped:
                        entries.append(AclEntry("user", mapped))
                elif member_type in {"group", "department", "group_id"}:
                    mapped = self.config.group_map.get(member_id)
                    if mapped:
                        entries.append(AclEntry("group", mapped))
            page_token = str(data.get("page_token") or "")
            if not data.get("has_more") or not page_token:
                break
        return entries


def _payload(response: httpx.Response, label: str) -> dict:
    if response.status_code >= 400:
        raise ConnectorError(f"feishu {label} failed: HTTP {response.status_code} {response.text[:200]}")
    try:
        payload = response.json()
    except ValueError as error:
        raise ConnectorError(f"feishu {label} returned invalid JSON") from error
    if payload.get("code", 0) != 0:
        raise ConnectorError(f"feishu {label} failed: {payload.get('msg') or payload.get('code')}")
    return payload


def _iso_time(epoch: str) -> str:
    try:
        value = int(epoch)
    except (TypeError, ValueError):
        return ""
    return datetime.fromtimestamp(value, UTC).isoformat() if value > 0 else ""

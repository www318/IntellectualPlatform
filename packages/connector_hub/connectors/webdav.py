"""WebDAV 连接器（Nextcloud/ownCloud/通用 WebDAV）。

使用 PROPFIND Depth: 1 递归列举目录，ETag/Last-Modified 作为版本，GET 读取
文件。凭证通过环境变量引用，不在配置中保存密码。
"""
from __future__ import annotations

import fnmatch
import mimetypes
import os
import posixpath
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import unquote, urljoin, urlparse

import httpx

from packages.connector_hub.models import AclEntry, ConnectorError, DiscoveryResult, SourceResource, SyncState

DAV = "{DAV:}"
PROPFIND_BODY = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:">
  <d:prop>
    <d:resourcetype/>
    <d:getcontentlength/>
    <d:getlastmodified/>
    <d:getetag/>
  </d:prop>
</d:propfind>"""


@dataclass
class WebdavConfig:
    url: str
    username_env: str = ""
    password_env: str = ""
    include: tuple[str, ...] = ("*",)
    exclude: tuple[str, ...] = ()
    max_bytes: int = 20 * 1024 * 1024
    verify_tls: bool = True
    default_users: tuple[str, ...] = ()
    default_groups: tuple[str, ...] = ()
    metadata: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict) -> "WebdavConfig":
        if not isinstance(payload, dict):
            raise ConnectorError("webdav config must be an object")
        url = str(payload.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            raise ConnectorError("webdav connector requires an absolute config.url")
        return cls(
            url=url if url.endswith("/") else url + "/",
            username_env=str(payload.get("username_env") or ""),
            password_env=str(payload.get("password_env") or ""),
            include=tuple(payload.get("include") or ("*",)),
            exclude=tuple(payload.get("exclude") or ()),
            max_bytes=max(1, int(payload.get("max_bytes", 20 * 1024 * 1024))),
            verify_tls=bool(payload.get("verify_tls", True)),
            default_users=tuple(payload.get("default_users") or ()),
            default_groups=tuple(payload.get("default_groups") or ()),
            metadata=dict(payload.get("metadata") or {}),
        )


def _matches(relative: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(relative, pattern) for pattern in patterns)


class WebdavConnector:
    kind = "webdav"

    def __init__(self, config: dict, client: httpx.Client | None = None) -> None:
        self.config = WebdavConfig.from_dict(config)
        self._client = client

    def _http(self) -> httpx.Client:
        if self._client is None:
            username = os.getenv(self.config.username_env, "") if self.config.username_env else ""
            password = os.getenv(self.config.password_env, "") if self.config.password_env else ""
            self._client = httpx.Client(
                timeout=20.0, verify=self.config.verify_tls, follow_redirects=True,
                auth=(username, password) if username or password else None,
            )
        return self._client

    def validate(self) -> None:
        response = self._http().request(
            "PROPFIND", self.config.url, content=PROPFIND_BODY,
            headers={"Depth": "0", "Content-Type": "application/xml"},
        )
        if response.status_code not in {207, 200}:
            raise ConnectorError(f"webdav PROPFIND failed: HTTP {response.status_code}")

    def discover(self, state: SyncState) -> DiscoveryResult:
        resources: list[SourceResource] = []
        self._walk(self.config.url, set(), resources, depth=0)
        resources.sort(key=lambda item: item.external_id)
        return DiscoveryResult(resources=resources, cursor="", complete=True)

    def _walk(self, url: str, visited: set[str], resources: list[SourceResource], depth: int) -> None:
        if url in visited or depth > 32:
            return
        visited.add(url)
        response = self._http().request(
            "PROPFIND", url, content=PROPFIND_BODY,
            headers={"Depth": "1", "Content-Type": "application/xml"},
        )
        if response.status_code not in {207, 200}:
            raise ConnectorError(f"webdav PROPFIND failed for {url}: HTTP {response.status_code}")
        for item in self._parse(response.text, url):
            if item["collection"]:
                if item["url"] != url:
                    self._walk(item["url"], visited, resources, depth + 1)
                continue
            relative = self._relative(item["url"])
            if not relative or not _matches(relative, self.config.include) or _matches(relative, self.config.exclude):
                continue
            resources.append(SourceResource(
                external_id=relative,
                name=posixpath.basename(relative),
                uri=item["url"],
                media_type=_media_type(relative),
                size=item["size"],
                modified_at=item["modified_at"],
                checksum=item["etag"],
            ))

    def _parse(self, body: str, base_url: str) -> list[dict]:
        try:
            root = ET.fromstring(body)
        except ET.ParseError as error:
            raise ConnectorError("webdav returned invalid XML") from error
        items = []
        for response in root.findall(f"{DAV}response"):
            href = response.findtext(f"{DAV}href")
            if not href:
                continue
            url = urljoin(base_url, href)
            if urlparse(url).netloc != urlparse(self.config.url).netloc:
                continue
            prop = response.find(f"{DAV}propstat/{DAV}prop")
            if prop is None:
                continue
            collection = prop.find(f"{DAV}resourcetype/{DAV}collection") is not None
            raw_size = prop.findtext(f"{DAV}getcontentlength") or "0"
            try:
                size = int(raw_size)
            except ValueError:
                size = 0
            items.append({
                "url": url,
                "collection": collection,
                "size": size,
                "modified_at": _http_date(prop.findtext(f"{DAV}getlastmodified") or ""),
                "etag": (prop.findtext(f"{DAV}getetag") or "").strip('"'),
            })
        return items

    def _relative(self, url: str) -> str:
        base_path = urlparse(self.config.url).path
        path = urlparse(url).path
        if not path.startswith(base_path):
            return ""
        return unquote(path[len(base_path):]).strip("/")

    def read(self, resource: SourceResource) -> bytes:
        response = self._http().get(resource.uri)
        if response.status_code >= 400:
            raise ConnectorError(f"webdav GET failed: HTTP {response.status_code}")
        content = response.content
        if len(content) > self.config.max_bytes:
            raise ConnectorError(f"file exceeds {self.config.max_bytes} bytes: {resource.external_id}")
        return content

    def acl(self, resource: SourceResource) -> list[AclEntry]:
        entries = [AclEntry("user", user) for user in self.config.default_users]
        entries.extend(AclEntry("group", group) for group in self.config.default_groups)
        return entries


def _http_date(value: str) -> str:
    if not value:
        return ""
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _media_type(path: str) -> str:
    if path.lower().endswith(".md"):
        return "text/markdown"
    guessed, _ = mimetypes.guess_type(path)
    return guessed or "application/octet-stream"

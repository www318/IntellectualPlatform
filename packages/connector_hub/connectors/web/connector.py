"""Web Source Connector（Connector Protocol 的同步实现）。

发现阶段只列 URL 与上次校验和；读取阶段调用 Browser Runtime 的异步抓取，
由 ``asyncio.run`` 桥接现有同步 SyncEngine。Temporal Activity 通过
``asyncio.to_thread`` 调用，因此这里不会有运行中的事件循环。
"""
from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime
from typing import Any

from packages.connector_hub.connectors.web.models import WebConfig, WebFetcher
from packages.connector_hub.connectors.web.normalizer import normalize
from packages.connector_hub.models import (
    AclEntry,
    ConnectorError,
    DiscoveryResult,
    SourceResource,
    SyncState,
)
from services.browser_runtime.schemas import BrowserFetchRequest, BrowserFetchResult
from services.browser_runtime.security import validate_fetch_url


class WebConnector:
    kind = "web"

    def __init__(self, config: dict, fetcher: WebFetcher | None = None) -> None:
        self.config = WebConfig.from_dict(config)
        self.fetcher = fetcher
        self._metadata: dict[str, dict[str, Any]] = {}

    def validate(self) -> None:
        for url in self.config.urls:
            validate_fetch_url(
                url,
                allow_private=self.config.allow_private,
                allowed_hosts=self.config.allowed_hosts,
            )

    def discover(self, state: SyncState) -> DiscoveryResult:
        resources: list[SourceResource] = []
        for url in self.config.urls:
            if not self.config.selected(url):
                continue
            # 不复用上次 checksum/version：网页可能已变化，必须重新抓取才能判断。
            # SyncEngine 读完后比较内容哈希，未变化不会创建新版本。
            resources.append(SourceResource(
                external_id=url,
                name=url,
                uri=url,
                media_type="text/markdown",
                modified_at=datetime.now(UTC).isoformat(),
                metadata={"source_type": "web", "source_url": url, **self.config.metadata},
            ))
        return DiscoveryResult(resources=resources, cursor="", complete=True)

    def read(self, resource: SourceResource) -> bytes:
        result = self._fetch(resource.uri or resource.external_id)
        content = result.content.encode("utf-8")
        resource.name = result.title or resource.external_id
        resource.size = len(content)
        resource.modified_at = result.fetched_at.isoformat()
        resource.checksum = result.content_hash
        self._metadata[resource.external_id] = normalize(result)
        # DatabaseSink 会把 resource.metadata 合并进 documents.metadata。
        resource.metadata = {**self.config.metadata, **self._metadata[resource.external_id]}
        return content

    def acl(self, resource: SourceResource) -> list[AclEntry]:
        # 公共网页不带源站 ACL；空列表表示按租户默认可见。
        return []

    def metadata_for(self, external_id: str) -> dict[str, Any]:
        return self._metadata.get(external_id, {})

    def _fetch(self, url: str) -> BrowserFetchResult:
        if self.fetcher is not None:
            return asyncio.run(self.fetcher.fetch(BrowserFetchRequest(
                url=url,
                format=self.config.format,
                wait=self.config.wait,
                tenant_id=self.config.tenant_id,
            )))
        from services.agent_runtime.tools.browser.runtime import get_browser_manager

        return asyncio.run(get_browser_manager().fetch(BrowserFetchRequest(
            url=url,
            format=self.config.format,
            wait=self.config.wait,
            tenant_id=self.config.tenant_id,
        )))

    @staticmethod
    def digest(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

"""Web Connector 配置。"""
from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from typing import Protocol

from packages.connector_hub.models import ConnectorError
from packages.browser_contract.schemas import BrowserFetchRequest, BrowserFetchResult


class WebFetcher(Protocol):
    async def fetch(self, request: BrowserFetchRequest) -> BrowserFetchResult: ...


@dataclass(frozen=True, slots=True)
class WebConfig:
    urls: tuple[str, ...]
    include: tuple[str, ...] = ("*",)
    exclude: tuple[str, ...] = ()
    format: str = "markdown"
    wait: str = "done"
    obey_robots: bool = True
    allow_private: bool = False
    allowed_hosts: tuple[str, ...] = ()
    tenant_id: str | None = None
    metadata: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict) -> "WebConfig":
        if not isinstance(payload, dict):
            raise ConnectorError("web config must be an object")
        raw_urls = payload.get("urls") or ([payload["url"]] if payload.get("url") else [])
        urls = tuple(str(item).strip() for item in raw_urls if str(item).strip())
        if not urls:
            raise ConnectorError("web connector requires at least one url")
        if len(urls) > 200:
            raise ConnectorError("web connector supports at most 200 urls")
        return cls(
            urls=urls,
            include=tuple(str(item) for item in (payload.get("include") or ("*",))),
            exclude=tuple(str(item) for item in (payload.get("exclude") or ())),
            format=str(payload.get("format") or "markdown"),
            wait=str(payload.get("wait") or "done"),
            obey_robots=bool(payload.get("obey_robots", True)),
            allow_private=bool(payload.get("allow_private", False)),
            allowed_hosts=tuple(str(item).lower() for item in (payload.get("allowed_hosts") or ())),
            tenant_id=str(payload.get("tenant_id") or "").strip() or None,
            metadata=dict(payload.get("metadata") or {}),
        )

    def selected(self, url: str) -> bool:
        if not any(fnmatch.fnmatch(url, pattern) for pattern in self.include):
            return False
        return not any(fnmatch.fnmatch(url, pattern) for pattern in self.exclude)

"""URL → Moli → BrowserFetchResult 的无状态抓取链路。"""
from __future__ import annotations

from services.browser_runtime.config import BrowserRuntimeConfig
from services.browser_runtime.moli_client import MoliClient, MoliError
from services.browser_runtime.schemas import BrowserFetchRequest, BrowserFetchResult
from services.browser_runtime.security import validate_fetch_url

CONTENT_TYPES = {
    "markdown": "text/markdown",
    "html": "text/html",
    "json": "application/json",
    "semantic_tree_text": "text/plain",
    "screenshot": "image/png",
}


def _title_from_markdown(content: str) -> str | None:
    for line in content.splitlines()[:20]:
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()[:300] or None
    return None


class BrowserFetcher:
    def __init__(self, client: MoliClient, config: BrowserRuntimeConfig | None = None) -> None:
        self.client = client
        self.config = config or BrowserRuntimeConfig.from_env()

    async def fetch(self, request: BrowserFetchRequest) -> BrowserFetchResult:
        safe_url = validate_fetch_url(
            request.url,
            allow_private=self.config.allow_private_hosts,
            allowed_hosts=self.config.allowed_hosts,
        )
        timeout = request.timeout_seconds or self.config.timeout_seconds
        raw = await self.client.fetch(
            safe_url,
            dump=request.format,
            wait=request.wait,
            wait_selector=request.wait_selector,
            timeout=timeout,
            obey_robots=self.config.obey_robots,
        )
        try:
            version = await self.client.version()
        except MoliError:
            # 版本号缺失不影响正文交付。
            version = "unknown"
        title = _title_from_markdown(raw.content) if request.format == "markdown" else None
        return BrowserFetchResult.build(
            url=safe_url,
            content=raw.content,
            content_type=CONTENT_TYPES.get(request.format, "text/plain"),
            extraction_method=f"moli.{request.format}",
            browser_version=version,
            title=title,
        )

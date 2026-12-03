"""搜索供应商适配器：把各家 JSON 收敛成 ``SearchResult``。

新增供应商只需要实现 ``SearchProvider.search``；Gateway 与 Agent 都不感知
具体协议。任何供应商异常都在这里收敛为 ``ProviderError``，由 Gateway 决定
是降级还是整体失败。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone

import httpx

from services import metrics
from services.web_search.models import SearchRequest, SearchResult


class ProviderError(RuntimeError):
    """供应商返回异常或不可用。"""


def _published(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    for parser in (datetime.fromisoformat,):
        try:
            parsed = parser(text)
        except ValueError:
            continue
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


class SearchProvider(ABC):
    name: str = "base"

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        # 供应商级告警（例如某些引擎超时），由 Gateway 汇总后回传给 Agent。
        self.warnings: list[str] = []

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout, transport=self._transport,
                                 follow_redirects=False, headers={"User-Agent": "IPX-WebSearch/1.0"})

    @abstractmethod
    async def search(self, request: SearchRequest, *, timeout: float) -> list[SearchResult]:
        """返回按相关性排序的结果；调用方负责融合与去重。"""


class SearXNGProvider(SearchProvider):
    name = "searxng"

    def __init__(self, base_url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(transport=transport)
        self.base_url = base_url.rstrip("/")

    async def search(self, request: SearchRequest, *, timeout: float) -> list[SearchResult]:
        params = {"q": request.query, "format": "json", "language": request.language}
        if request.time_range:
            params["time_range"] = request.time_range
        try:
            async with self._client(timeout) as client:
                response = await client.get(f"{self.base_url}/search", params=params)
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPError as error:
            raise ProviderError(f"searxng 请求失败：{error}") from error
        except ValueError as error:
            raise ProviderError("searxng 返回了非 JSON 响应（检查 settings.yml 是否允许 json 格式）") from error
        results: list[SearchResult] = []
        unresponsive = payload.get("unresponsive_engines") or []
        self.warnings = [f"{name}: {reason}" for name, reason in unresponsive]
        for name, _reason in unresponsive:
            engine = "".join(
                char for char in str(name).lower()
                if char.isalnum() or char in {"_", "-"}
            )[:50] or "unknown"
            metrics.inc("ipx_web_search_engine_failures_total", {
                "provider": self.name,
                "engine": engine,
            })
        for index, item in enumerate(payload.get("results") or []):
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            results.append(SearchResult(
                title=str(item.get("title") or url)[:300],
                url=url,
                snippet=str(item.get("content") or "")[:2000],
                provider=self.name,
                rank=index + 1,
                published_at=_published(item.get("publishedDate")),
            ))
        return results[: request.limit]


class TavilyProvider(SearchProvider):
    name = "tavily"

    def __init__(self, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(transport=transport)
        self.api_key = api_key

    async def search(self, request: SearchRequest, *, timeout: float) -> list[SearchResult]:
        body = {"query": request.query, "max_results": request.limit, "search_depth": "basic",
                "include_answer": False}
        try:
            async with self._client(timeout) as client:
                response = await client.post("https://api.tavily.com/search", json=body,
                                             headers={"Authorization": f"Bearer {self.api_key}"})
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPError as error:
            raise ProviderError(f"tavily 请求失败：{error}") from error
        except ValueError as error:
            raise ProviderError("tavily 返回了非 JSON 响应") from error
        return [
            SearchResult(
                title=str(item.get("title") or item.get("url"))[:300],
                url=str(item.get("url") or ""),
                snippet=str(item.get("content") or "")[:2000],
                provider=self.name, rank=index + 1,
                published_at=_published(item.get("published_date")),
            )
            for index, item in enumerate(payload.get("results") or [])
            if item.get("url")
        ][: request.limit]


class BraveProvider(SearchProvider):
    name = "brave"

    def __init__(self, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(transport=transport)
        self.api_key = api_key

    async def search(self, request: SearchRequest, *, timeout: float) -> list[SearchResult]:
        params = {"q": request.query, "count": min(request.limit, 20)}
        try:
            async with self._client(timeout) as client:
                response = await client.get("https://api.search.brave.com/res/v1/web/search",
                                            params=params,
                                            headers={"X-Subscription-Token": self.api_key,
                                                     "Accept": "application/json"})
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPError as error:
            raise ProviderError(f"brave 请求失败：{error}") from error
        except ValueError as error:
            raise ProviderError("brave 返回了非 JSON 响应") from error
        items = ((payload.get("web") or {}).get("results") or [])
        return [
            SearchResult(
                title=str(item.get("title") or item.get("url"))[:300],
                url=str(item.get("url") or ""),
                snippet=str(item.get("description") or "")[:2000],
                provider=self.name, rank=index + 1,
            )
            for index, item in enumerate(items)
            if item.get("url")
        ][: request.limit]


class ExaProvider(SearchProvider):
    name = "exa"

    def __init__(self, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(transport=transport)
        self.api_key = api_key

    async def search(self, request: SearchRequest, *, timeout: float) -> list[SearchResult]:
        body = {"query": request.query, "numResults": request.limit,
                "contents": {"text": {"maxCharacters": 1200}}}
        try:
            async with self._client(timeout) as client:
                response = await client.post("https://api.exa.ai/search", json=body,
                                             headers={"x-api-key": self.api_key})
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPError as error:
            raise ProviderError(f"exa 请求失败：{error}") from error
        except ValueError as error:
            raise ProviderError("exa 返回了非 JSON 响应") from error
        return [
            SearchResult(
                title=str(item.get("title") or item.get("url"))[:300],
                url=str(item.get("url") or ""),
                snippet=str(item.get("text") or "")[:2000],
                provider=self.name, rank=index + 1,
                published_at=_published(item.get("publishedDate")),
            )
            for index, item in enumerate(payload.get("results") or [])
            if item.get("url")
        ][: request.limit]


def build_providers(provider_config, *, transport: httpx.AsyncBaseTransport | None = None) -> list[SearchProvider]:
    """按环境变量组装已配置的供应商；未配置的不会出现在列表里。"""
    providers: list[SearchProvider] = []
    if provider_config.searxng_url:
        providers.append(SearXNGProvider(provider_config.searxng_url, transport=transport))
    if provider_config.tavily_api_key:
        providers.append(TavilyProvider(provider_config.tavily_api_key, transport=transport))
    if provider_config.brave_api_key:
        providers.append(BraveProvider(provider_config.brave_api_key, transport=transport))
    if provider_config.exa_api_key:
        providers.append(ExaProvider(provider_config.exa_api_key, transport=transport))
    return providers

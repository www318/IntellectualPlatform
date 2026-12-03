"""Search Gateway：并发查询多个供应商，做 URL 归一化、去重与 RRF 融合。

融合只解决"排序"，不代表内容可信；来源可信度由 ``evidence`` 层结合域名、
时效与原文覆盖情况判断。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

from services.web_search.models import SearchRequest, SearchResult
from services.web_search.providers import ProviderError, SearchProvider
from services import metrics

logger = logging.getLogger("ipx.web_search")


def normalize_url(url: str) -> str:
    """去掉 fragment、默认端口与末尾斜杠，避免同一网页被当成多条证据。"""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    port = parts.port
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower() or "https", netloc, path, parts.query, ""))


def reciprocal_rank_fusion(rankings: list[list[SearchResult]], *, k: int = 60) -> list[SearchResult]:
    """RRF：每个供应商只贡献排名，不贡献分数，避免各家打分尺度不可比。"""
    merged: dict[str, SearchResult] = {}
    scores: dict[str, float] = {}
    providers: dict[str, list[str]] = {}
    for ranking in rankings:
        for position, result in enumerate(ranking, start=1):
            key = normalize_url(result.url)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + position)
            providers.setdefault(key, []).append(result.provider)
            current = merged.get(key)
            if current is None:
                merged[key] = SearchResult(
                    title=result.title, url=key, snippet=result.snippet,
                    provider=result.provider, rank=position, published_at=result.published_at,
                )
            elif len(result.snippet) > len(current.snippet):
                current.snippet = result.snippet
    ordered = sorted(merged.items(), key=lambda item: scores[item[0]], reverse=True)
    fused: list[SearchResult] = []
    for rank, (key, result) in enumerate(ordered, start=1):
        result.rank = rank
        result.provider = "+".join(dict.fromkeys(providers.get(key, [result.provider])))
        fused.append(result)
    return fused


@dataclass(slots=True)
class SearchOutcome:
    results: list[SearchResult] = field(default_factory=list)
    failures: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


async def search(query: str, *, providers: list[SearchProvider], limit: int,
                 timeout: float, language: str = "all", time_range: str | None = None) -> SearchOutcome:
    """并发搜索；单个供应商失败只记录，不拖垮整体。"""
    if not providers:
        raise ProviderError("没有可用的搜索供应商（配置 SEARXNG_URL 或某个 API Key）")
    request = SearchRequest(query=query, limit=limit, language=language, time_range=time_range)
    async def call_provider(provider: SearchProvider):
        started = time.monotonic()
        status = "error"
        try:
            response = await asyncio.wait_for(provider.search(request, timeout=timeout), timeout=timeout)
            status = "success" if response else "empty"
            return response
        except (asyncio.TimeoutError, TimeoutError) as error:
            status = "timeout"
            raise error
        except Exception as error:
            message = str(error).lower()
            status = "timeout" if "timeout" in message or "timed out" in message else "error"
            raise
        finally:
            metrics.inc("ipx_web_search_provider_requests_total", {
                "provider": provider.name, "status": status,
            })
            metrics.observe("ipx_web_search_provider_seconds", time.monotonic() - started, {
                "provider": provider.name,
            })

    responses = await asyncio.gather(
        *(call_provider(provider) for provider in providers),
        return_exceptions=True,
    )
    outcome = SearchOutcome()
    rankings: list[list[SearchResult]] = []
    for provider, response in zip(providers, responses):
        if isinstance(response, BaseException):
            outcome.failures[provider.name] = (
                "timeout" if isinstance(response, (asyncio.TimeoutError, TimeoutError))
                else str(response)[:300] or type(response).__name__
            )
            logger.warning("web search provider %s failed: %s", provider.name, response)
            continue
        rankings.append(response)
        outcome.warnings.extend(getattr(provider, "warnings", []) or [])
    outcome.results = reciprocal_rank_fusion(rankings)
    return outcome

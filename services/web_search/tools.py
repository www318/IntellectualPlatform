"""Web Intelligence 对外的三个操作：web_search / web_fetch / web_research。

Agent 与 MCP 共用这一层，保证"网页证据 + 引用校验"只有一份实现。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time

import httpx

from services.model_gateway.client import get_chat_client
from services.web_search.config import ProviderConfig, SearchConfig, web_search_enabled
from services.web_search.evidence import (
    build_context,
    build_evidence,
    content_score,
    extractive_answer,
    score_result,
    validate_citations,
    web_citation,
)
from services.web_search.fetch import FetchError, fetch_document
from services.web_search.gateway import normalize_url, search
from services.web_search.models import WebDocument
from services.web_search.providers import build_providers

logger = logging.getLogger("ipx.web_tools")

REWRITE_PROMPT = (
    "你是搜索查询改写器。根据用户问题生成最多 3 条互补的搜索查询，覆盖不同角度。"
    '只输出 JSON：{"queries":["..."]}'
)
ANSWER_PROMPT = (
    "你是检索增强问答助手。只使用给定 Sources 回答，逐条标注 [web-xxx] 证据编号；"
    "资料不足时明确说明缺什么，不要编造。"
)


class WebSearchDisabled(RuntimeError):
    """功能未启用或没有可用供应商。"""


def _require_ready(providers) -> None:
    if not web_search_enabled():
        raise WebSearchDisabled(
            "互联网搜索未启用：设置 IPX_WEB_SEARCH_ENABLED=true 并配置 SEARXNG_URL 或搜索 API Key"
        )
    if not providers:
        raise WebSearchDisabled(
            "没有可用的搜索供应商：配置 SEARXNG_URL、TAVILY_API_KEY、BRAVE_SEARCH_API_KEY 或 EXA_API_KEY"
        )


def _rewrite_queries(question: str, client, limit: int) -> list[str]:
    if client is not None:
        try:
            result = client.complete(
                [{"role": "system", "content": REWRITE_PROMPT}, {"role": "user", "content": question}],
                temperature=0.0, max_tokens=300,
            )
            text = result.text.strip()
            start, end = text.find("{"), text.rfind("}")
            payload = json.loads(text[start:end + 1]) if start >= 0 and end > start else {}
            queries = [str(item).strip() for item in payload.get("queries", []) if str(item).strip()]
            if queries:
                return queries[:limit]
        except Exception:
            logger.warning("query rewrite failed, falling back to heuristics", exc_info=True)
    return [question, f"{question} official documentation", f"{question} github"][:limit]


async def web_search(query: str, limit: int = 8, *, transport: httpx.AsyncBaseTransport | None = None,
                     providers=None) -> dict:
    cfg = SearchConfig.from_env()
    provider_list = providers if providers is not None else build_providers(
        ProviderConfig.from_env(), transport=transport,
    )
    _require_ready(provider_list)
    cleaned = (query or "").strip()
    if len(cleaned) < 2:
        raise ValueError("query 至少 2 个字符")
    outcome = await search(cleaned, providers=provider_list, limit=max(1, min(limit, cfg.max_results_per_query)),
                           timeout=cfg.timeout_seconds)
    return {
        "query": cleaned,
        "results": [
            {"title": item.title, "url": item.url, "snippet": item.snippet[:500],
             "provider": item.provider, "rank": item.rank}
            for item in outcome.results
        ],
        # 搜索结果本身也是证据：把每条结果映射成引用，界面才能展示来源。
        # citation_status=search_result 表明只核验到搜索摘要，尚未抓取正文。
        "citations": [
            {
                "source_type": "web",
                "evidence_id": f"web-search-{hashlib.sha1(normalize_url(item.url).encode()).hexdigest()[:12]}",
                "title": item.title,
                "filename": item.title,
                "url": item.url,
                "source_url": item.url,
                "text": item.snippet[:500],
                "snippet": item.snippet[:500],
                "providers": [item.provider],
                "rank": item.rank,
                "citation_status": "search_result",
            }
            for item in outcome.results
        ],
        "failures": outcome.failures,
        "warnings": outcome.warnings,
        "providers": [provider.name for provider in provider_list],
    }


async def web_fetch(url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> dict:
    cfg = SearchConfig.from_env()
    provider_cfg = ProviderConfig.from_env()
    if not web_search_enabled():
        raise WebSearchDisabled("网页读取未启用：设置 IPX_WEB_SEARCH_ENABLED=true")
    document = await fetch_document(
        url, max_bytes=cfg.max_page_bytes, timeout=cfg.fetch_timeout_seconds,
        allow_private=provider_cfg.include_private_hosts, transport=transport,
    )
    fetched_at = document.fetched_at.isoformat()
    citation = {
        "source_type": "web",
        "evidence_id": f"web-fetch-{document.content_hash[:12]}",
        "title": document.title,
        "filename": document.title,
        "url": document.url,
        "source_url": document.url,
        "text": document.content[:800],
        "fetched_at": fetched_at,
        "published_at": document.published_at.isoformat() if document.published_at else None,
        "citation_status": "fetched",
    }
    return {
        "url": document.url,
        "title": document.title,
        "content": document.content[:8000],
        "content_hash": document.content_hash,
        "media_type": document.media_type,
        "fetched_at": fetched_at,
        "published_at": document.published_at.isoformat() if document.published_at else None,
        "citations": [citation],
    }


async def web_research(question: str, *, transport: httpx.AsyncBaseTransport | None = None,
                       providers=None, client=None) -> dict:
    """多轮检索 → 抓取 → 证据排序 → 带引用回答；预算耗尽时带部分证据返回。"""
    cfg = SearchConfig.from_env()
    provider_list = providers if providers is not None else build_providers(
        ProviderConfig.from_env(), transport=transport,
    )
    _require_ready(provider_list)
    provider_cfg = ProviderConfig.from_env()
    target = (question or "").strip()
    if len(target) < 4:
        raise ValueError("研究目标太短")
    client = client if client is not None else _safe_client()
    deadline = time.monotonic() + cfg.timeout_seconds * cfg.max_rounds

    queries = _rewrite_queries(target, client, cfg.max_queries_per_round)
    seen: dict[str, tuple] = {}
    failures: dict[str, str] = {}
    warnings: list[str] = []

    semaphore = asyncio.Semaphore(cfg.concurrency)

    async def search_query(query: str):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise asyncio.TimeoutError("research search budget exhausted")
        async with semaphore:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError("research search budget exhausted")
            return await asyncio.wait_for(
                search(
                    query,
                    providers=provider_list,
                    limit=cfg.max_results_per_query,
                    timeout=min(cfg.timeout_seconds, remaining),
                ),
                timeout=remaining,
            )

    search_outcomes = await asyncio.gather(
        *(search_query(query) for query in queries),
        return_exceptions=True,
    )
    for index, (query, outcome) in enumerate(zip(queries, search_outcomes), start=1):
        if isinstance(outcome, BaseException):
            failures[f"query_{index}"] = (
                "搜索预算耗尽" if isinstance(outcome, (asyncio.TimeoutError, TimeoutError))
                else str(outcome)[:300] or type(outcome).__name__
            )
            continue
        failures.update(outcome.failures)
        warnings.extend(outcome.warnings)
        for result in outcome.results:
            key = normalize_url(result.url)
            score = score_result(result, target)
            previous = seen.get(key)
            if previous is None or score > previous[0]:
                seen[key] = (score, result)

    ranked = sorted(seen.values(), key=lambda item: item[0], reverse=True)[: cfg.max_pages_to_fetch]

    async def fetch_ranked(item):
        score, result = item
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise asyncio.TimeoutError("research fetch budget exhausted")
        async with semaphore:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError("research fetch budget exhausted")
            document = await asyncio.wait_for(
                fetch_document(
                    result.url,
                    max_bytes=cfg.max_page_bytes,
                    timeout=min(cfg.fetch_timeout_seconds, remaining),
                    allow_private=provider_cfg.include_private_hosts,
                    transport=transport,
                ),
                timeout=remaining,
            )
        final_score = round(0.5 * score + 0.5 * content_score(target, document.content), 4)
        return document, final_score, result.provider.split("+")

    fetch_outcomes = await asyncio.gather(
        *(fetch_ranked(item) for item in ranked),
        return_exceptions=True,
    )
    documents: list[tuple[WebDocument, float, list[str]]] = []
    for item, outcome in zip(ranked, fetch_outcomes):
        if isinstance(outcome, BaseException):
            result = item[1]
            failures[result.url] = (
                "网页抓取预算耗尽" if isinstance(outcome, (asyncio.TimeoutError, TimeoutError))
                else str(outcome)[:200] or type(outcome).__name__
            )
            continue
        documents.append(outcome)

    # 同一篇内容被多个域名转载时只留得分最高的一条。
    deduped: dict[str, tuple] = {}
    for item in documents:
        key = item[0].content_hash
        if key not in deduped or item[1] > deduped[key][1]:
            deduped[key] = item
    documents = list(deduped.values())

    evidence = build_evidence(documents, limit=cfg.max_evidence)
    answer, citations, dropped = _answer(target, evidence, client)
    cited_ids = {item["evidence_id"] for item in citations}
    # Publish fetched sources as structured citations even when the answer model
    # omitted markers. citation_status makes that distinction explicit.
    citations = [
        web_citation(item, citation_status="cited" if item.evidence_id in cited_ids else "retrieved")
        for item in evidence
    ]
    return {
        "question": target,
        "answer": answer,
        "citations": citations,
        "dropped_citations": dropped,
        "evidence_count": len(evidence),
        "evidence": [
            web_citation(item, citation_status="retrieved")
            for item in evidence
        ],
        "queries": queries,
        "failures": failures,
        "warnings": warnings,
    }


def _safe_client():
    try:
        return get_chat_client()
    except Exception:
        logger.warning("no chat client for web research, using extractive answer", exc_info=True)
        return None


def _answer(question: str, evidence, client) -> tuple[str, list[dict], list[str]]:
    if not evidence:
        return "没有检索到可用的互联网资料。", [], []
    if client is None:
        answer = extractive_answer(question, evidence)
    else:
        try:
            result = client.complete(
                [{"role": "system", "content": ANSWER_PROMPT},
                 {"role": "user", "content": build_context(question, evidence)}],
                temperature=0.1, max_tokens=900,
            )
            answer = result.text.strip()
        except Exception:
            logger.warning("grounded generation failed, falling back to extractive", exc_info=True)
            answer = extractive_answer(question, evidence)
    citations, dropped = validate_citations(answer, evidence)
    if dropped:
        answer += f"\n\n（已剔除 {len(dropped)} 条无法核实的引用：{', '.join(dropped)}）"
    return answer, citations, dropped


async def run_tool(name: str, arguments: dict) -> dict:
    """Agent / MCP 的统一入口：按工具名分发，参数缺失给出明确错误。"""
    if name == "web_search":
        return await web_search(str(arguments.get("query") or ""), int(arguments.get("limit") or 8))
    if name == "web_fetch":
        return await web_fetch(str(arguments.get("url") or ""))
    if name == "web_research":
        return await web_research(str(arguments.get("question") or ""))
    raise ValueError(f"unknown web tool: {name}")

"""Web Intelligence 对外的三个操作：web_search / web_fetch / web_research。

Agent 与 MCP 共用这一层，保证"网页证据 + 引用校验"只有一份实现。
"""
from __future__ import annotations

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
)
from services.web_search.fetch import FetchError, fetch_document
from services.web_search.gateway import normalize_url, search
from services.web_search.models import WebDocument
from services.web_search.providers import ProviderError, build_providers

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
    return {
        "url": document.url,
        "title": document.title,
        "content": document.content[:8000],
        "content_hash": document.content_hash,
        "media_type": document.media_type,
        "published_at": document.published_at.isoformat() if document.published_at else None,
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
    for query in queries:
        if time.monotonic() > deadline:
            break
        try:
            outcome = await search(query, providers=provider_list,
                                   limit=cfg.max_results_per_query, timeout=cfg.timeout_seconds)
        except ProviderError as error:
            failures["search"] = str(error)[:300]
            break
        failures.update(outcome.failures)
        warnings.extend(outcome.warnings)
        for result in outcome.results:
            key = normalize_url(result.url)
            score = score_result(result, target)
            previous = seen.get(key)
            if previous is None or score > previous[0]:
                seen[key] = (score, result)

    ranked = sorted(seen.values(), key=lambda item: item[0], reverse=True)[: cfg.max_pages_to_fetch]
    documents: list[tuple[WebDocument, float, list[str]]] = []
    for score, result in ranked:
        if time.monotonic() > deadline:
            break
        try:
            document = await fetch_document(
                result.url, max_bytes=cfg.max_page_bytes, timeout=cfg.fetch_timeout_seconds,
                allow_private=provider_cfg.include_private_hosts, transport=transport,
            )
        except (FetchError, ValueError) as error:
            failures[result.url] = str(error)[:200]
            continue
        # 用正文回头修正排序：摘要里的关键词命中不代表页面真的回答了问题。
        final_score = round(0.5 * score + 0.5 * content_score(target, document.content), 4)
        documents.append((document, final_score, result.provider.split("+")))

    # 同一篇内容被多个域名转载时只留得分最高的一条。
    deduped: dict[str, tuple] = {}
    for item in documents:
        key = item[0].content_hash
        if key not in deduped or item[1] > deduped[key][1]:
            deduped[key] = item
    documents = list(deduped.values())

    evidence = build_evidence(documents, limit=cfg.max_evidence)
    answer, citations, dropped = _answer(target, evidence, client)
    return {
        "question": target,
        "answer": answer,
        "citations": citations,
        "dropped_citations": dropped,
        "evidence_count": len(evidence),
        "evidence": [
            {"evidence_id": item.evidence_id, "title": item.title, "url": item.url,
             "score": item.score, "providers": item.providers}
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

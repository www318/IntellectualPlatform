"""证据层：排序、编号、引用校验。

规则：``evidence_id`` 只由后端生成；模型的回答必须引用这些 id，校验不通过
的引用会被剔除并显式标记，而不是原样透传给用户。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from services.web_search.models import Evidence, SearchResult, WebDocument

_CITATION = re.compile(r"\[(web-\d{3})\]")
_AUTHORITATIVE = (
    "docs.rs", "github.com", "developer.mozilla.org", "docs.python.org", "rust-lang.org",
    "go.dev", "kubernetes.io", "ietf.org", "w3.org", "arxiv.org",
)
_STOPWORDS = {"the", "a", "an", "of", "to", "in", "is", "and", "for", "如何", "什么", "怎么", "的", "是"}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", text.lower())
    return {word for word in words if word not in _STOPWORDS and len(word) > 1}


def score_result(result: SearchResult, question: str) -> float:
    """相关性以问题词覆盖为主，权威域名与新鲜度只做小幅加权。"""
    query = _tokens(question)
    haystack = _tokens(f"{result.title} {result.snippet}")
    overlap = len(query & haystack) / max(1, len(query))
    authority = 0.15 if any(domain in result.url for domain in _AUTHORITATIVE) else 0.0
    freshness = 0.0
    if result.published_at:
        age_days = (datetime.now(timezone.utc) - result.published_at).days
        freshness = 0.1 if age_days < 365 else 0.0
    return round(overlap + authority + freshness + max(0.0, 0.2 - result.rank * 0.01), 4)


def content_score(question: str, content: str) -> float:
    """正文命中率：搜索摘要可能夸大相关度，抓取后的正文才是判断依据。"""
    query = _tokens(question)
    body = _tokens(content[:4000])
    return round(len(query & body) / max(1, len(query)), 4)


def build_evidence(documents: list[tuple[WebDocument, float, list[str]]], *, limit: int) -> list[Evidence]:
    ordered = sorted(documents, key=lambda item: item[1], reverse=True)[:limit]
    evidence: list[Evidence] = []
    for index, (document, score, providers) in enumerate(ordered, start=1):
        evidence.append(Evidence(
            evidence_id=f"web-{index:03d}",
            title=document.title,
            url=document.url,
            content=document.content,
            fetched_at=document.fetched_at,
            content_hash=document.content_hash,
            score=score,
            published_at=document.published_at,
            providers=list(providers),
        ))
    return evidence


def build_context(question: str, evidence: list[Evidence]) -> str:
    blocks = "\n\n".join(item.as_prompt_block() for item in evidence)
    return (
        f"Question:\n{question}\n\nSources:\n\n{blocks}\n\n"
        "只能使用上面的 Sources 作答，并在每条结论后标注证据编号，例如 [web-001]。"
        "如果资料不足，直接说明缺少什么，不要编造。"
    )


def validate_citations(answer: str, evidence: list[Evidence]) -> tuple[list[dict], list[str]]:
    """返回 (合法引用, 被剔除的编号)。未知编号一律剔除。"""
    known = {item.evidence_id: item for item in evidence}
    cited: list[dict] = []
    dropped: list[str] = []
    for match in dict.fromkeys(_CITATION.findall(answer)):
        item = known.get(match)
        if item is None:
            dropped.append(match)
            continue
        cited.append(web_citation(item, citation_status="cited"))
    return cited, dropped


def web_citation(item: Evidence, *, citation_status: str) -> dict:
    """Map a fetched evidence record to the common citation shape used by chat."""
    return {
        "source_type": "web",
        "evidence_id": item.evidence_id,
        "title": item.title,
        "filename": item.title,
        "url": item.url,
        "source_url": item.url,
        "text": item.content[:800],
        "fetched_at": item.fetched_at.isoformat(),
        "published_at": item.published_at.isoformat() if item.published_at else None,
        "providers": item.providers,
        "score": item.score,
        "citation_status": citation_status,
    }


def extractive_answer(question: str, evidence: list[Evidence]) -> str:
    """没有可用模型时的确定性兜底：直接摘录最高分证据并保留编号。"""
    if not evidence:
        return "没有检索到可用的互联网资料。"
    top = evidence[0]
    excerpt = top.content.strip().replace("\n", " ")[:600]
    return f"根据检索到的资料（原文摘录，非自动总结）：\n[{top.evidence_id}] {excerpt}"

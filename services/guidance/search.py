"""确定性词法检索：中文扩展后与指南元数据、正文打分。

评分严格按 spec §6.3：标题、摘要、正文（截断 4000 字符）、标签、显式技术栈、
路径 glob 与环境调整。排序固定为 ``(-score, -title_hits, slug)``，同一输入
永远得到同一顺序；不需要模型调用，也不访问数据库。
"""
from __future__ import annotations

import fnmatch
import re
import time
from collections.abc import Iterable, Sequence

from services.guidance import synonyms
from services.guidance.models import Guide, GuideMatch, SearchResult
from services.text_terms import terms

MIN_SCORE = 3
SNIPPET_CHARS = 320
BODY_SCAN_CHARS = 4000

_PARAGRAPH_SPLIT = re.compile(r"\n\s*\n")


def expand_query(query: str) -> set[str]:
    """原始查询分词 ∪ 中文同义词扩展。"""
    return terms(query) | synonyms.expand(query)


def search(
    guides: Iterable[Guide],
    query: str,
    *,
    technologies: Sequence[str] = (),
    environment: str = "web",
    paths: Sequence[str] = (),
    limit: int = 5,
) -> SearchResult:
    started = time.monotonic()
    tokens = expand_query(query)
    requested_technologies = _normalized(technologies)
    current_environment = (environment or "web").strip().lower()
    max_results = max(0, limit)

    qualified: list[tuple[int, int, str, Guide, tuple[str, ...]]] = []
    for guide in guides:
        title_hits = len(tokens & terms(guide.title))
        summary_hits = len(tokens & terms(guide.summary))
        body_hits = min(len(tokens & terms(guide.body[:BODY_SCAN_CHARS])), 8)
        tag_hits = len(tokens & terms(" ".join(guide.tags)))
        tech_hits = len(requested_technologies & _normalized(guide.technologies))
        path_hit = _path_hit(guide.applies_to, paths)
        env_adjust = _env_adjust(guide.environments, current_environment)
        score = (
            3 * title_hits
            + 2 * summary_hits
            + body_hits
            + 2 * tag_hits
            + 3 * tech_hits
            + path_hit
            + env_adjust
        )
        if score < MIN_SCORE:
            continue
        haystack = terms(f"{guide.title} {guide.summary} {' '.join(guide.tags)}")
        matched_terms = tuple(sorted(tokens & haystack))
        qualified.append((score, title_hits, guide.slug, guide, matched_terms))

    qualified.sort(key=lambda item: (-item[0], -item[1], item[2]))
    excluded = max(0, len(qualified) - max_results)
    matches = tuple(
        GuideMatch(guide=guide, score=score, title_hits=title_hits, matched_terms=matched_terms)
        for score, title_hits, _slug, guide, matched_terms in qualified[:max_results]
    )
    elapsed_ms = int((time.monotonic() - started) * 1000)
    return SearchResult(
        matches=matches,
        queried_terms=tuple(sorted(tokens)),
        excluded=excluded,
        elapsed_ms=elapsed_ms,
    )


def snippet(guide: Guide, limit: int = SNIPPET_CHARS) -> str:
    """摘要优先，缺失时取正文首个非标题段落；超长截断并追加省略号。"""
    text = (guide.summary or "").strip()
    if not text:
        for paragraph in _PARAGRAPH_SPLIT.split(guide.body or ""):
            candidate = paragraph.strip()
            if candidate and not candidate.startswith("#"):
                text = candidate
                break
    text = " ".join(text.split())
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _normalized(values: Sequence[str]) -> set[str]:
    return {item.strip().lower() for item in values if item and item.strip()}


def _path_hit(applies_to: Sequence[str], paths: Sequence[str]) -> int:
    if not applies_to or not paths:
        return 0
    for pattern in applies_to:
        for path in paths:
            if _glob_match(pattern, path):
                return 4
    return 0


def _glob_match(pattern: str, path: str) -> bool:
    """``*.tsx`` 需要匹配 ``web/src/A.tsx``：同时对完整路径与 basename 匹配。"""
    candidate = (path or "").replace("\\", "/")
    if fnmatch.fnmatchcase(candidate, pattern):
        return True
    basename = candidate.rsplit("/", 1)[-1]
    return fnmatch.fnmatchcase(basename, pattern)


def _env_adjust(environments: Sequence[str], environment: str) -> int:
    labeled = _normalized(environments)
    if labeled and environment not in labeled:
        return -3
    return 0

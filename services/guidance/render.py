"""把检索命中的指南截断并渲染成可注入上下文的片段。

单篇正文上限 1800 字符，整体预算默认 5000。超长时截断并保留来源三元组
（release / slug / content_hash），不静默丢弃出处；预算不足时宁可少注入，
也不让指南段挤占规范、经验等更高优先级内容。
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from services.guidance.models import Guide, GuideMatch

if TYPE_CHECKING:  # 仅类型引用，保持本模块不依赖数据库
    from services.guidance.corpus import Release

GUIDE_CHARS = 1800
MIN_RENDER_CHARS = 300
_SEPARATOR_CHARS = 4


def excerpt(body: str, limit: int = GUIDE_CHARS) -> tuple[str, bool, int]:
    """截断正文，返回 ``(文本, 是否截断, 省略字符数)``。"""
    text = body or ""
    if limit <= 0:
        return "", bool(text), len(text)
    if len(text) <= limit:
        return text, False, 0
    head = text[: limit - 1].rstrip()
    rendered = head + "…"
    return rendered, True, len(text) - len(rendered)


@dataclass(frozen=True, slots=True)
class RenderedGuide:
    label: str
    text: str
    source: str
    slug: str
    content_hash: str
    chars: int
    truncated: bool


def render_matches(
    matches: Sequence[GuideMatch],
    release: "Release",
    *,
    budget_chars: int = 5000,
) -> tuple[tuple[RenderedGuide, ...], int]:
    """按检索顺序装入预算，返回 ``(渲染结果, 注入字符数)``。"""
    rendered: list[RenderedGuide] = []
    injected = 0
    for match in matches:
        guide = match.guide
        source = _source(guide, release)
        remaining = budget_chars - injected
        if remaining <= 0:
            break
        text, truncated, _omitted = excerpt(guide.body, GUIDE_CHARS)
        if len(text) + len(source) + _SEPARATOR_CHARS > remaining:
            available = remaining - len(source) - _SEPARATOR_CHARS
            if remaining < MIN_RENDER_CHARS or available <= 0:
                break
            text, truncated, _omitted = excerpt(guide.body, available)
        cost = len(text) + len(source) + _SEPARATOR_CHARS
        rendered.append(
            RenderedGuide(
                label=guide.title,
                text=text,
                source=source,
                slug=guide.slug,
                content_hash=guide.content_hash,
                chars=len(text),
                truncated=truncated,
            )
        )
        injected += cost
    return tuple(rendered), injected


def _source(guide: Guide, release: "Release") -> str:
    release_id = getattr(release, "id", "") or ""
    return f"指南「{guide.title}」· {release_id[:8]}/{guide.slug}@{guide.content_hash[:8]}"

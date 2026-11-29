"""Web Intelligence 的统一数据模型。

不同搜索引擎返回的 JSON 结构差异很大，Agent 不能直接依赖任何一家的字段，
所以所有适配器统一收敛到 ``SearchResult`` / ``WebDocument``，引用只认
``Evidence.evidence_id``。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass(slots=True)
class SearchRequest:
    query: str
    limit: int = 8
    language: str = "all"
    time_range: str | None = None


@dataclass(slots=True)
class SearchResult:
    title: str
    url: str
    snippet: str
    provider: str
    rank: int
    published_at: datetime | None = None


@dataclass(slots=True)
class WebDocument:
    url: str
    title: str
    content: str
    fetched_at: datetime
    content_hash: str
    published_at: datetime | None = None
    media_type: str = "text/html"

    @classmethod
    def build(cls, *, url: str, title: str, content: str, content_hash: str,
              media_type: str = "text/html", published_at: datetime | None = None) -> "WebDocument":
        return cls(url=url, title=title, content=content, fetched_at=datetime.now(timezone.utc),
                   content_hash=content_hash, published_at=published_at, media_type=media_type)


@dataclass(slots=True)
class Evidence:
    """一条可被引用的网页证据；``evidence_id`` 由后端生成，模型只能引用它。"""

    evidence_id: str
    title: str
    url: str
    content: str
    fetched_at: datetime
    content_hash: str
    score: float = 0.0
    published_at: datetime | None = None
    providers: list[str] = field(default_factory=list)

    def as_prompt_block(self) -> str:
        return (
            f"[{self.evidence_id}]\nTitle: {self.title}\nURL: {self.url}\n"
            f"Content: {self.content[:1600]}"
        )

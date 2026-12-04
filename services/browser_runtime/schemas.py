"""Browser Runtime 的统一数据契约。

与 ``services.web_search`` 保持一致使用 stdlib dataclass；``to_dict()`` 负责在
进入 API / 消息体时把 ``fetched_at`` 序列化成 ISO 8601 字符串。
"""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

SUPPORTED_FORMATS = frozenset({"markdown", "html", "json", "semantic_tree_text", "screenshot"})


@dataclass(frozen=True, slots=True)
class BrowserFetchRequest:
    url: str
    format: str = "markdown"
    wait: str = "done"
    wait_selector: str | None = None
    timeout_seconds: float | None = None
    tenant_id: str | None = None

    def __post_init__(self) -> None:
        if not (self.url or "").strip():
            raise ValueError("url 不能为空")
        if self.format not in SUPPORTED_FORMATS:
            raise ValueError(f"不支持的提取格式：{self.format}")


@dataclass(frozen=True, slots=True)
class MoliResult:
    """Moli 子进程的一次原始执行结果。"""

    url: str
    content: str
    format: str
    return_code: int
    stderr: str = ""
    duration_seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class BrowserFetchResult:
    """IPX 对外的抓取结果；元数据由 IPX 补齐，不假设 Moli 输出包含这些字段。"""

    requested_url: str
    final_url: str
    content: str
    content_type: str
    fetched_at: datetime
    content_hash: str
    extraction_method: str
    browser_version: str = ""
    title: str | None = None
    status_code: int | None = None

    @classmethod
    def build(cls, *, url: str, content: str, content_type: str, extraction_method: str,
              browser_version: str = "", title: str | None = None) -> "BrowserFetchResult":
        return cls(
            requested_url=url,
            # moli fetch 的 markdown 输出不返回跳转链；不能凭空断言最终地址。
            # 等接入 --dump json / CDP 元数据后再更新此字段。
            final_url=url,
            content=content,
            content_type=content_type,
            fetched_at=datetime.now(timezone.utc),
            content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            extraction_method=extraction_method,
            browser_version=browser_version,
            title=title,
            status_code=None,
        )

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["fetched_at"] = self.fetched_at.isoformat()
        return payload

"""安全网页抓取：手动跟随重定向，每一跳都重新做 SSRF 校验。"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from urllib.parse import urljoin

import httpx

from services.web_search.extract import extract_article, plain_text
from services.web_search.models import WebDocument
from services.web_search.security import UnsafeURLError, validate_url

logger = logging.getLogger("ipx.web_fetch")

MAX_REDIRECTS = 3
TEXT_TYPES = {"text/html", "application/xhtml+xml", "text/plain", "application/json", "text/markdown"}
BLOCKED_TYPES = {"application/pdf", "application/octet-stream"}


class FetchError(RuntimeError):
    """抓取失败：网络错误、内容类型不支持或正文为空。"""


def _media_type(header: str) -> str:
    return (header or "").split(";")[0].strip().lower()


async def fetch_document(url: str, *, max_bytes: int = 2_000_000, timeout: float = 15.0,
                         allow_private: bool = False,
                         transport: httpx.AsyncBaseTransport | None = None) -> WebDocument:
    current = validate_url(url, allow_private=allow_private)
    async with httpx.AsyncClient(timeout=timeout, transport=transport,
                                 follow_redirects=False,
                                 headers={"User-Agent": "IPX-WebFetch/1.0 (+https://ipx.local)"}) as client:
        for _ in range(MAX_REDIRECTS + 1):
            try:
                async with client.stream("GET", current) as response:
                    if response.is_redirect:
                        location = response.headers.get("location", "")
                        if not location:
                            raise FetchError("重定向缺少 Location")
                        current = validate_url(urljoin(current, location), allow_private=allow_private)
                        continue
                    if response.status_code >= 400:
                        raise FetchError(f"HTTP {response.status_code}")
                    media_type = _media_type(response.headers.get("content-type", ""))
                    if media_type in BLOCKED_TYPES:
                        raise FetchError(f"暂不支持的内容类型：{media_type}")
                    if media_type and media_type not in TEXT_TYPES:
                        raise FetchError(f"不在允许范围的内容类型：{media_type}")
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            raise FetchError(f"页面超过 {max_bytes} 字节上限")
                        chunks.append(chunk)
                    body = b"".join(chunks)
                    encoding = response.encoding or "utf-8"
                    content = body.decode(encoding, errors="replace")
                    if media_type in {"text/html", "application/xhtml+xml"} or not media_type:
                        title, text = extract_article(content)
                    else:
                        title, text = "", plain_text(content)
                    if not text:
                        raise FetchError("页面没有可提取的正文")
                    return WebDocument.build(
                        url=str(response.url),
                        title=(title or str(response.url))[:300],
                        content=text,
                        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                        media_type=media_type or "text/html",
                        published_at=_published(response.headers.get("last-modified")),
                    )
            except UnsafeURLError:
                raise
            except httpx.HTTPError as error:
                raise FetchError(f"抓取失败：{error}") from error
    raise FetchError("重定向次数过多")


def _published(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        from email.utils import parsedate_to_datetime
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

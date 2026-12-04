"""browser_extract：从抓取正文或活动会话中提取结构化内容。"""
from __future__ import annotations

import hashlib
import re

from services.agent_runtime.tools.browser.fetch import browser_fetch
from services.agent_runtime.tools.browser.runtime import get_browser_manager


def _title_from_content(content: str) -> str | None:
    for line in content.splitlines()[:20]:
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()[:300] or None
    return None


def _clean(content: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", content.strip())
    return text[:8000]


async def browser_extract(
    content: str | None = None,
    url: str | None = None,
    session_id: str | None = None,
    selector: str = "body",
    tenant_id: str | None = None,
) -> dict:
    if session_id:
        if not tenant_id:
            raise ValueError("browser_extract 使用会话时必须提供 tenant_id")
        result = await get_browser_manager().execute_action(
            session_id, {"type": "extract", "selector": selector}, tenant_id,
        )
        result["extraction_method"] = "browser.cdp"
        return result

    if content is None and url:
        fetched = await browser_fetch(url, tenant_id=tenant_id)
        content = fetched["content"]
        url = fetched["final_url"]
    if not content:
        raise ValueError("browser_extract 需要 content、url 或 session_id 之一")

    text = _clean(content)
    return {
        "url": url,
        "title": _title_from_content(text),
        "selector": "inline",
        "content_type": "text/markdown",
        "content": text,
        "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "extraction_method": "browser.inline",
    }

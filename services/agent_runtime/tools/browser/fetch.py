"""browser_fetch：Moli 无状态抓取。"""
from __future__ import annotations

from services.agent_runtime.tools.browser.runtime import get_browser_manager
from services.browser_runtime.schemas import BrowserFetchRequest


async def browser_fetch(url: str, format: str = "markdown", wait: str = "done",
                        tenant_id: str | None = None) -> dict:
    manager = get_browser_manager()
    result = await manager.fetch(BrowserFetchRequest(
        url=url,
        format=format,
        wait=wait,
        tenant_id=tenant_id,
    ))
    payload = result.to_dict()
    # 网页正文可能很大；进入模型上下文前截断，完整内容由连接器落库。
    payload["content"] = payload["content"][:8000]
    return payload

"""browser_navigate：在已有会话中跳转；不创建隐式全局浏览器。"""
from __future__ import annotations

from services.agent_runtime.tools.browser.runtime import get_browser_manager


async def browser_navigate(
    session_id: str,
    url: str,
    tenant_id: str | None = None,
    wait_until: str = "domcontentloaded",
) -> dict:
    if not tenant_id:
        raise ValueError("browser_navigate 必须提供 tenant_id")
    result = await get_browser_manager().execute_action(
        session_id,
        {"type": "navigate", "url": url, "wait_until": wait_until},
        tenant_id,
    )
    return {"tool": "web_browser_navigate", **result}

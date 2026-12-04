"""browser_interact：点击/输入/滚动/截图；敏感动作在执行前拒绝。"""
from __future__ import annotations

from services.agent_runtime.tools.browser.runtime import get_browser_manager
from services.browser_runtime.actions import classify_action


async def browser_interact(
    session_id: str,
    action: dict,
    tenant_id: str | None = None,
) -> dict:
    if not tenant_id:
        raise ValueError("browser_interact 必须提供 tenant_id")
    risk = classify_action(action)
    if risk == "CRITICAL":
        raise PermissionError(f"浏览器动作风险过高（{risk}），已拒绝执行")
    result = await get_browser_manager().execute_action(session_id, action, tenant_id)
    return {"tool": "web_browser_interact", **result}

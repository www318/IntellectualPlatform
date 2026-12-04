"""服务端浏览器工具：SearXNG 发现 + Moli/Browser Runtime 访问与操作。

注意：``browser_navigate`` / ``browser_click`` / ``browser_fill`` 是 V091 定义的
桌面 device 工具，服务端工具统一使用 ``web_browser_*`` 前缀，避免同名冲突。
"""
from __future__ import annotations

from services.agent_runtime.tools.browser.schemas import BROWSER_TOOL_NAMES, TOOL_SCHEMAS

__all__ = ["BROWSER_TOOL_NAMES", "TOOL_SCHEMAS"]

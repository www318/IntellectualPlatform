"""Browser Runtime → Web Connector 的抓取器适配器。

Web Connector 定义在 packages 层，只认识 ``WebFetcher`` 协议；真正调用
``services.agent_runtime.tools.browser.runtime.get_browser_manager`` 的依赖由
services 层在这里注入（依赖倒置），避免 packages → services 的反向引用。
"""
from __future__ import annotations

from packages.browser_contract.schemas import BrowserFetchRequest, BrowserFetchResult


class BrowserRuntimeFetcher:
    """把进程内 BrowserManager（或远程客户端）包装成 ``WebFetcher``。"""

    async def fetch(self, request: BrowserFetchRequest) -> BrowserFetchResult:
        # 延迟导入：保持 Browser Runtime 可选依赖不被 services.connector_hub 的导入时加载，
        # 也让测试可以替换 services.agent_runtime.tools.browser.runtime 中的单例。
        from services.agent_runtime.tools.browser.runtime import get_browser_manager

        return await get_browser_manager().fetch(request)


__all__ = ["BrowserRuntimeFetcher"]

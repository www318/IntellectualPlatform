"""BrowserManager 的进程内单例；可切换为独立 Browser Runtime 的 HTTP 客户端。"""
from __future__ import annotations

import os
from typing import Any

_MANAGER: Any = None


def get_browser_manager():
    global _MANAGER
    if _MANAGER is None:
        base_url = os.getenv("IPX_BROWSER_RUNTIME_URL", "").strip()
        if base_url:
            from services.browser_runtime.client import RemoteBrowserManager

            _MANAGER = RemoteBrowserManager(
                base_url, os.getenv("IPX_INTERNAL_TOKEN", "").strip(),
            )
        else:
            from services.browser_runtime.manager import BrowserManager

            _MANAGER = BrowserManager()
    return _MANAGER


def set_browser_manager(manager: Any) -> None:
    """测试注入点。"""
    global _MANAGER
    _MANAGER = manager


def reset_browser_manager() -> None:
    global _MANAGER
    _MANAGER = None

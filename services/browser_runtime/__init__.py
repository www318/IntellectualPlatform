"""IPX Browser Runtime：Moli 的统一适配层。

提供无状态抓取、有状态 CDP 会话、Web Connector、Temporal 抓取工作流及内部
HTTP 服务。有状态能力默认关闭，需显式启用。
"""
from __future__ import annotations

from services.browser_runtime.actions import classify_action
from services.browser_runtime.audit import record_browser_audit
from services.browser_runtime.client import RemoteBrowserManager
from services.browser_runtime.config import BrowserRuntimeConfig, browser_runtime_enabled
from services.browser_runtime.fetcher import BrowserFetcher
from services.browser_runtime.manager import (
    BrowserManager,
    BrowserRuntimeDisabled,
)
from services.browser_runtime.moli_client import (
    MoliClient,
    MoliCommandError,
    MoliError,
    MoliOutputTooLargeError,
    MoliTimeoutError,
    MoliUnavailableError,
)
from services.browser_runtime.playwright_adapter import (
    BrowserAutomationUnavailable,
    PlaywrightAdapter,
)
from services.browser_runtime.schemas import (
    BrowserFetchRequest,
    BrowserFetchResult,
    MoliResult,
)
from services.browser_runtime.security import (
    RobotsDisallowed,
    RobotsPolicy,
    TenantBudgetExceeded,
    UnsafeURLError,
    check_tenant_budget,
    validate_fetch_url,
)
from services.browser_runtime.session import (
    BrowserSession,
    SessionManager,
    StatefulBrowserUnavailable,
    TenantIsolationError,
)

__all__ = [
    "BrowserAutomationUnavailable",
    "BrowserFetchRequest",
    "BrowserFetchResult",
    "BrowserFetcher",
    "BrowserManager",
    "BrowserRuntimeConfig",
    "BrowserRuntimeDisabled",
    "BrowserSession",
    "MoliClient",
    "MoliCommandError",
    "MoliError",
    "MoliOutputTooLargeError",
    "MoliResult",
    "MoliTimeoutError",
    "MoliUnavailableError",
    "PlaywrightAdapter",
    "RemoteBrowserManager",
    "RobotsDisallowed",
    "RobotsPolicy",
    "SessionManager",
    "StatefulBrowserUnavailable",
    "TenantBudgetExceeded",
    "TenantIsolationError",
    "UnsafeURLError",
    "browser_runtime_enabled",
    "check_tenant_budget",
    "classify_action",
    "record_browser_audit",
    "validate_fetch_url",
]

"""Browser Runtime 对上层（Agent Tools / Worker）的统一门面。

无状态抓取与有状态会话共用配置、安全边界、指标和 trace；有状态能力必须显式
开启，且会话按租户隔离。
"""
from __future__ import annotations

import logging
import time
from typing import Any

from services.browser_runtime.actions import classify_action
from services.browser_runtime.config import BrowserRuntimeConfig
from services.browser_runtime.fetcher import BrowserFetcher
from services.browser_runtime.moli_client import MoliClient, MoliError
from services.browser_runtime.playwright_adapter import PlaywrightAdapter
from services.browser_runtime.schemas import BrowserFetchRequest, BrowserFetchResult
from services.browser_runtime.security import TenantBudgetExceeded, check_tenant_budget
from services.browser_runtime.session import (
    BrowserSession,
    SessionManager,
    StatefulBrowserUnavailable,
    TenantIsolationError,
)
from services.metrics import inc, observe
from services.observability import record_exception, span

logger = logging.getLogger("ipx.browser_runtime")


class BrowserRuntimeDisabled(RuntimeError):
    """Browser Runtime 未启用。"""


class BrowserManager:
    def __init__(
        self,
        config: BrowserRuntimeConfig | None = None,
        client: MoliClient | None = None,
    ) -> None:
        self.config = config or BrowserRuntimeConfig.from_env()
        self.client = client or MoliClient(
            binary=self.config.binary,
            timeout=self.config.timeout_seconds,
            max_output_bytes=self.config.max_output_bytes,
            max_stderr_bytes=self.config.max_stderr_bytes,
            concurrency=self.config.max_concurrency,
        )
        self.fetcher = BrowserFetcher(self.client, self.config)
        self.sessions = SessionManager(self.config)
        self.adapter = PlaywrightAdapter(self.config)

    async def fetch(self, request: BrowserFetchRequest | str) -> BrowserFetchResult:
        """抓取一个网页；字符串参数等价于默认 markdown 请求。"""
        req = BrowserFetchRequest(url=request) if isinstance(request, str) else request
        self._require_enabled()
        tenant = req.tenant_id or "anonymous"
        allowed, _, retry_after = check_tenant_budget(tenant, self.config.tenant_budget_per_minute)
        if not allowed:
            inc("ipx_browser_fetch_total", {"status": "rate_limited", "format": req.format})
            raise TenantBudgetExceeded(f"租户浏览器预算耗尽，{retry_after} 秒后重试")

        started = time.monotonic()
        with span(
            "browser.fetch",
            {"browser.url": req.url, "browser.format": req.format, "tenant.id": req.tenant_id},
        ) as current:
            try:
                result = await self.fetcher.fetch(req)
            except Exception as error:
                record_exception(current, error)
                inc("ipx_browser_fetch_total", {"status": "error", "format": req.format})
                logger.warning("browser fetch failed url=%s error=%s", req.url, error)
                raise
        inc("ipx_browser_fetch_total", {"status": "ok", "format": req.format})
        observe("ipx_browser_fetch_seconds", time.monotonic() - started, {"format": req.format})
        return result

    async def health_check(self) -> dict[str, Any]:
        """返回 Moli 与会话管理器状态；不抛异常，便于健康检查接口直接使用。"""
        state: dict[str, Any] = {
            "enabled": self.config.enabled,
            "serve_enabled": self.config.serve_enabled,
            "binary": self.config.binary,
            "concurrency": self.config.max_concurrency,
            "active_sessions": self.sessions.active_count(),
            "version": None,
            "error": None,
        }
        if not self.config.enabled:
            state["error"] = "Browser Runtime 未启用"
            return state
        try:
            state["version"] = await self.client.version()
        except MoliError as error:
            state["error"] = str(error)
        return state

    async def create_session(self, context: dict[str, Any]) -> str:
        tenant_id = str(context.get("tenant_id") or "").strip()
        if not tenant_id:
            raise ValueError("创建浏览器会话必须提供 tenant_id")
        session = await self.sessions.create(
            tenant_id, profile_id=context.get("profile_id"),
        )
        return session.session_id

    async def close_session(self, session_id: str) -> None:
        await self.adapter.close(session_id)
        await self.sessions.close(session_id)

    async def execute_action(self, session_id: str, action: dict[str, Any],
                             tenant_id: str | None = None) -> dict[str, Any]:
        """由调用方提供 tenant_id 做会话归属校验；不给时拒绝执行。"""
        if not tenant_id:
            raise TenantIsolationError("执行浏览器动作必须提供 tenant_id")
        session: BrowserSession = await self.sessions.get(session_id, tenant_id)
        kind = str(action.get("type") or action.get("action") or "").strip().lower()
        started = time.monotonic()
        status = "ok"
        try:
            if kind == "navigate":
                result = await self.adapter.navigate(
                    session,
                    str(action.get("url") or ""),
                    wait_until=str(action.get("wait_until") or "domcontentloaded"),
                )
            elif kind == "extract":
                result = await self.adapter.extract(
                    session,
                    selector=str(action.get("selector") or "body"),
                    dump=str(action.get("dump") or "text"),
                )
            else:
                result = await self.adapter.interact(session, action)
            return result
        except Exception:
            status = "error"
            raise
        finally:
            inc("ipx_browser_action_total", {"status": status, "action": kind or "unknown",
                                             "risk": classify_action(action)})
            observe(
                "ipx_browser_action_seconds", time.monotonic() - started,
                {"action": kind or "unknown"},
            )

    def _require_enabled(self) -> None:
        if not self.config.enabled:
            raise BrowserRuntimeDisabled(
                "Browser Runtime 未启用：设置 IPX_BROWSER_RUNTIME_ENABLED=true"
            )

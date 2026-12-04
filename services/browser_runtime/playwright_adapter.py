"""通过 Playwright/CDP 驱动 Moli Serve 的有状态浏览器。

Playwright 只作为可选客户端依赖；未安装时明确报错，不影响无状态抓取。
所有导航与子请求都经过 IPX 的 URL 校验，robots.txt 也由 IPX 自己检查。
"""
from __future__ import annotations

import base64
import hashlib
import logging
from typing import Any

from services.browser_runtime.actions import classify_action
from services.browser_runtime.config import BrowserRuntimeConfig
from services.browser_runtime.security import (
    RobotsDisallowed,
    RobotsPolicy,
    validate_fetch_url,
    validate_request_url,
)
from services.browser_runtime.session import BrowserSession

logger = logging.getLogger("ipx.browser_runtime.playwright")

WAIT_UNTIL = frozenset({"load", "domcontentloaded", "networkidle", "commit"})


class BrowserAutomationUnavailable(RuntimeError):
    """Playwright 客户端不可用或 CDP 连接失败。"""


class PlaywrightAdapter:
    def __init__(self, config: BrowserRuntimeConfig, robots: RobotsPolicy | None = None) -> None:
        self.config = config
        self.robots = robots or RobotsPolicy(
            user_agent=config.user_agent, ttl_seconds=config.session_ttl_seconds,
        )
        self._clients: dict[str, tuple[Any, Any, Any]] = {}

    async def _ensure_page(self, session: BrowserSession) -> Any:
        cached = self._clients.get(session.session_id)
        if cached is not None:
            return cached[2]
        try:
            from playwright.async_api import async_playwright
        except ImportError as error:
            raise BrowserAutomationUnavailable(
                "有状态浏览器需要 playwright：pip install 'playwright>=1.49,<2'"
            ) from error
        try:
            playwright = await async_playwright().start()
            browser = await playwright.chromium.connect_over_cdp(
                f"http://{self.config.serve_host}:{session.port}"
            )
            context = browser.contexts[0] if browser.contexts else await browser.new_context()
            page = context.pages[0] if context.pages else await context.new_page()
            self._clients[session.session_id] = (playwright, browser, page)
            await self._install_guards(page)
            return page
        except Exception as error:
            raise BrowserAutomationUnavailable(f"无法连接 Moli CDP：{error}") from error

    async def _install_guards(self, page: Any) -> None:
        async def guard(route, request) -> None:
            try:
                validate_request_url(
                    request.url,
                    allow_private=self.config.allow_private_hosts,
                    allowed_hosts=self.config.allowed_hosts,
                )
            except Exception:
                logger.warning("blocked browser subrequest: %s", request.url[:200])
                await route.abort()
                return
            await route.continue_()

        await page.route("**/*", guard)

    async def navigate(
        self, session: BrowserSession, url: str, *, wait_until: str = "domcontentloaded",
    ) -> dict:
        safe_url = validate_fetch_url(
            url,
            allow_private=self.config.allow_private_hosts,
            allowed_hosts=self.config.allowed_hosts,
        )
        if self.config.obey_robots and not await self.robots.allowed(
            safe_url, allow_private=self.config.allow_private_hosts,
        ):
            raise RobotsDisallowed(f"robots.txt 不允许访问：{safe_url}")
        if wait_until not in WAIT_UNTIL:
            raise ValueError(f"不支持的 wait_until：{wait_until}")
        page = await self._ensure_page(session)
        response = await page.goto(
            safe_url, wait_until=wait_until, timeout=int(self.config.timeout_seconds * 1000),
        )
        return {
            "requested_url": safe_url,
            "final_url": page.url,
            "status_code": response.status if response else None,
            "title": await page.title(),
        }

    async def extract(
        self, session: BrowserSession, *, selector: str = "body", dump: str = "text",
    ) -> dict:
        page = await self._ensure_page(session)
        if dump == "html":
            content = await page.content()
        else:
            content = await page.locator(selector).inner_text(
                timeout=int(self.config.timeout_seconds * 1000),
            )
        return {
            "url": page.url,
            "title": await page.title(),
            "selector": selector,
            "content_type": "text/html" if dump == "html" else "text/plain",
            "content": content,
            "content_hash": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        }

    async def interact(self, session: BrowserSession, action: dict) -> dict:
        kind = str(action.get("type") or action.get("action") or "").strip().lower()
        risk = classify_action(action)
        if risk == "CRITICAL":
            raise PermissionError(f"浏览器动作 {kind} 风险过高，已拒绝执行")
        page = await self._ensure_page(session)
        selector = str(action.get("selector") or "")
        timeout = int(self.config.timeout_seconds * 1000)
        if kind == "click":
            await page.locator(selector).click(timeout=timeout)
        elif kind == "fill":
            await page.locator(selector).fill(str(action.get("text") or ""), timeout=timeout)
        elif kind == "press":
            await page.keyboard.press(str(action.get("key") or "Enter"))
        elif kind == "select":
            await page.locator(selector).select_option(
                str(action.get("value") or ""), timeout=timeout,
            )
        elif kind == "scroll":
            await page.mouse.wheel(int(action.get("delta_x") or 0), int(action.get("delta_y") or 0))
        elif kind == "screenshot":
            image = await page.screenshot(full_page=bool(action.get("full_page")))
            return {
                "action": kind,
                "risk": risk,
                "status": "completed",
                "media_type": "image/png",
                "content_base64": base64.b64encode(image).decode("ascii"),
            }
        elif kind in {"read", "extract", "title"}:
            return {"action": kind, "risk": risk, "status": "completed",
                    "result": await self.extract(session, selector=selector or "body")}
        else:
            raise ValueError(f"不支持的浏览器动作：{kind}")
        return {"action": kind, "risk": risk, "status": "completed", "url": page.url}

    async def close(self, session_id: str) -> None:
        cached = self._clients.pop(session_id, None)
        if cached is None:
            return
        playwright, browser, _ = cached
        try:
            await browser.close()
        finally:
            await playwright.stop()

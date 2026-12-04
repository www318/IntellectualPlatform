"""Browser Runtime 的 URL 安全边界：SSRF、域名白名单、robots.txt 与租户预算。

无状态抓取复用 ``services.web_search.security`` 的校验，并把 ``--obey-robots``
交给 Moli；有状态导航的每一跳都由这里主动校验，因为 ``moli serve`` 不会自动
执行 robots.txt 检查。DNS 预检仍无法彻底消除浏览器进程内的 DNS Rebinding，
生产环境应同时依赖容器网络策略。
"""
from __future__ import annotations

import asyncio
import logging
import time
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from services.web_search.security import UnsafeURLError, validate_url

logger = logging.getLogger("ipx.browser_runtime.security")

MAX_ROBOTS_REDIRECTS = 3


class RobotsDisallowed(PermissionError):
    """robots.txt 不允许抓取该 URL。"""


class TenantBudgetExceeded(RuntimeError):
    """租户浏览器预算耗尽。"""


def validate_fetch_url(
    url: str,
    *,
    allow_private: bool = False,
    allowed_hosts: tuple[str, ...] = (),
) -> str:
    """校验抓取目标，返回规范化后的 URL；不安全时抛 ``UnsafeURLError``。"""
    safe = validate_url(url, allow_private=allow_private)
    if allowed_hosts:
        host = (urlsplit(safe).hostname or "").lower()
        if not any(host == item or host.endswith("." + item) for item in allowed_hosts):
            raise UnsafeURLError(f"目标主机 {host} 不在浏览器白名单内")
    return safe


def validate_request_url(url: str, *, allow_private: bool = False,
                         allowed_hosts: tuple[str, ...] = ()) -> str:
    """供 CDP 的 request 拦截器逐跳调用。"""
    return validate_fetch_url(url, allow_private=allow_private, allowed_hosts=allowed_hosts)


def check_tenant_budget(tenant_id: str, limit: int) -> tuple[bool, int, int]:
    """复用 API 层 Redis 固定窗口；无 Redis 时 fail-open 与现有策略一致。"""
    from services.api.ratelimit import check

    return check(f"{tenant_id}:browser", limit=limit)


class RobotsPolicy:
    """带 TTL 缓存的 robots.txt 检查；每个 host 最多缓存一条规则。"""

    def __init__(self, *, user_agent: str, ttl_seconds: int = 3600) -> None:
        self.user_agent = user_agent
        self.ttl_seconds = ttl_seconds
        self._cache: dict[str, tuple[float, RobotFileParser]] = {}
        self._lock = asyncio.Lock()

    async def allowed(self, url: str, *, allow_private: bool = False) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        async with self._lock:
            cached = self._cache.get(origin)
            if cached is not None and time.monotonic() - cached[0] < self.ttl_seconds:
                parser = cached[1]
            else:
                parser = await self._load(origin, allow_private=allow_private)
                self._cache[origin] = (time.monotonic(), parser)
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        return parser.can_fetch(self.user_agent, path)

    async def _load(self, origin: str, *, allow_private: bool) -> RobotFileParser:
        parser = RobotFileParser()
        parser.parse([])  # 默认允许；只有成功读取到 robots.txt 才覆盖。
        current = validate_fetch_url(f"{origin}/robots.txt", allow_private=allow_private)
        async with httpx.AsyncClient(
            timeout=5.0, follow_redirects=False, trust_env=False,
            headers={"User-Agent": self.user_agent},
        ) as client:
            for _ in range(MAX_ROBOTS_REDIRECTS + 1):
                try:
                    response = await client.get(current)
                except httpx.HTTPError as error:
                    logger.debug("robots.txt unavailable for %s: %s", origin, error)
                    return parser
                if response.is_redirect:
                    location = response.headers.get("location", "")
                    if not location:
                        return parser
                    current = validate_fetch_url(
                        urljoin(current, location), allow_private=allow_private,
                    )
                    continue
                if response.status_code == 404:
                    return parser
                if response.status_code >= 400:
                    # 403/5xx 视为不允许，避免绕过站点的明确限制。
                    parser.parse(["User-agent: *", "Disallow: /"])
                    return parser
                parser.parse(response.text.splitlines())
                return parser
        parser.parse(["User-agent: *", "Disallow: /"])
        return parser


__all__ = [
    "RobotsDisallowed",
    "RobotsPolicy",
    "TenantBudgetExceeded",
    "UnsafeURLError",
    "check_tenant_budget",
    "validate_fetch_url",
    "validate_request_url",
]

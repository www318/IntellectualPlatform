"""Browser Runtime 的运行配置与资源预算。

无状态抓取默认关闭；有状态浏览器会话（``moli serve``）必须再显式打开
``IPX_BROWSER_RUNTIME_SERVE_ENABLED``。所有限制都可通过环境变量收紧。
"""
from __future__ import annotations

import os
import shlex
from dataclasses import dataclass


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, *, minimum: int = 1, maximum: int = 1000) -> int:
    try:
        value = int(os.getenv(name, "") or default)
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def _env_tuple(name: str) -> tuple[str, ...]:
    return tuple(
        item.strip().lower()
        for item in (os.getenv(name) or "").split(",")
        if item.strip()
    )


def browser_runtime_enabled() -> bool:
    return _env_bool("IPX_BROWSER_RUNTIME_ENABLED", False)


@dataclass(frozen=True, slots=True)
class BrowserRuntimeConfig:
    enabled: bool
    serve_enabled: bool
    binary: str
    timeout_seconds: float
    max_concurrency: int
    max_output_bytes: int
    max_stderr_bytes: int
    allow_private_hosts: bool
    obey_robots: bool
    allowed_hosts: tuple[str, ...]
    tenant_budget_per_minute: int
    serve_host: str
    serve_port_start: int
    serve_args: tuple[str, ...]
    max_sessions_per_tenant: int
    session_ttl_seconds: int
    profile_root: str
    user_agent: str

    @classmethod
    def from_env(cls) -> "BrowserRuntimeConfig":
        template = (
            os.getenv("IPX_MOLI_SERVE_ARGS")
            or "--host {host} --port {port} --profile-dir {profile}"
        )
        return cls(
            enabled=browser_runtime_enabled(),
            serve_enabled=_env_bool("IPX_BROWSER_RUNTIME_SERVE_ENABLED", False),
            binary=(os.getenv("IPX_MOLI_BIN") or "moli").strip() or "moli",
            timeout_seconds=float(_env_int("IPX_MOLI_TIMEOUT_SECONDS", 30, minimum=1, maximum=300)),
            max_concurrency=_env_int("IPX_MOLI_MAX_CONCURRENCY", 4, maximum=32),
            max_output_bytes=_env_int(
                "IPX_MOLI_MAX_OUTPUT_BYTES",
                5 * 1024 * 1024,
                minimum=1024,
                maximum=100 * 1024 * 1024,
            ),
            max_stderr_bytes=_env_int(
                "IPX_MOLI_MAX_STDERR_BYTES",
                8 * 1024,
                minimum=256,
                maximum=1024 * 1024,
            ),
            allow_private_hosts=_env_bool("IPX_BROWSER_RUNTIME_ALLOW_PRIVATE_HOSTS", False),
            obey_robots=_env_bool("IPX_BROWSER_RUNTIME_OBEY_ROBOTS", True),
            allowed_hosts=_env_tuple("IPX_BROWSER_RUNTIME_ALLOWED_HOSTS"),
            tenant_budget_per_minute=_env_int(
                "IPX_BROWSER_RUNTIME_TENANT_BUDGET", 60, minimum=1, maximum=10000,
            ),
            serve_host=(os.getenv("IPX_MOLI_SERVE_HOST") or "127.0.0.1").strip(),
            serve_port_start=_env_int("IPX_MOLI_SERVE_PORT", 9222, minimum=1024, maximum=65500),
            serve_args=tuple(shlex.split(template)),
            max_sessions_per_tenant=_env_int("IPX_MOLI_MAX_SESSIONS", 4, maximum=32),
            session_ttl_seconds=_env_int("IPX_BROWSER_SESSION_TTL", 900, minimum=30, maximum=86400),
            profile_root=(
                os.getenv("IPX_BROWSER_PROFILE_ROOT") or "/var/lib/ipx/browser-profiles"
            ).strip(),
            user_agent=(os.getenv("IPX_BROWSER_USER_AGENT") or "IPX-BrowserRuntime/1.0").strip(),
        )

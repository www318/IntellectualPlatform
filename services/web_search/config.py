"""Web Search 的运行配置与预算。

约定：所有外部搜索能力默认关闭。Agent 只有在 ``IPX_WEB_SEARCH_ENABLED=true``
且至少配置了一个供应商时，才会看到 web 工具；关闭时不做静默降级，工具会明确
拒绝并说明缺哪个配置。
"""
from __future__ import annotations

import os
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


def web_search_enabled() -> bool:
    return _env_bool("IPX_WEB_SEARCH_ENABLED", False)


@dataclass(frozen=True, slots=True)
class SearchConfig:
    """单次搜索/研究的预算；全部可通过环境变量收紧或放宽。"""

    enabled: bool
    max_rounds: int
    max_queries_per_round: int
    max_results_per_query: int
    max_pages_to_fetch: int
    max_page_bytes: int
    timeout_seconds: float
    fetch_timeout_seconds: float
    max_evidence: int
    concurrency: int

    @classmethod
    def from_env(cls) -> "SearchConfig":
        return cls(
            enabled=web_search_enabled(),
            max_rounds=_env_int("IPX_WEB_SEARCH_MAX_ROUNDS", 2, maximum=5),
            max_queries_per_round=_env_int("IPX_WEB_SEARCH_MAX_QUERIES", 3, maximum=6),
            max_results_per_query=_env_int("IPX_WEB_SEARCH_MAX_RESULTS", 8, maximum=20),
            max_pages_to_fetch=_env_int("IPX_WEB_SEARCH_MAX_PAGES", 4, maximum=12),
            max_page_bytes=_env_int("IPX_WEB_SEARCH_MAX_PAGE_BYTES", 2_000_000, minimum=50_000, maximum=10_000_000),
            timeout_seconds=float(_env_int("IPX_WEB_SEARCH_TIMEOUT_SECONDS", 25, minimum=5, maximum=120)),
            fetch_timeout_seconds=float(_env_int("IPX_WEB_SEARCH_FETCH_TIMEOUT", 15, minimum=3, maximum=60)),
            max_evidence=_env_int("IPX_WEB_SEARCH_MAX_EVIDENCE", 6, maximum=12),
            concurrency=_env_int("IPX_WEB_SEARCH_CONCURRENCY", 4, maximum=8),
        )


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    """供应商地址与凭据一律来自环境变量，不写进数据库。"""

    searxng_url: str
    tavily_api_key: str
    brave_api_key: str
    exa_api_key: str
    include_private_hosts: bool

    @classmethod
    def from_env(cls) -> "ProviderConfig":
        return cls(
            searxng_url=(os.getenv("SEARXNG_URL") or os.getenv("IPX_SEARXNG_URL") or "").strip(),
            tavily_api_key=(os.getenv("TAVILY_API_KEY") or "").strip(),
            brave_api_key=(os.getenv("BRAVE_SEARCH_API_KEY") or "").strip(),
            exa_api_key=(os.getenv("EXA_API_KEY") or "").strip(),
            # 仅本地实验允许访问内网地址；生产必须保持 false。
            include_private_hosts=_env_bool("IPX_WEB_SEARCH_ALLOW_PRIVATE_HOSTS", False),
        )

    def configured(self) -> list[str]:
        found = []
        if self.searxng_url:
            found.append("searxng")
        if self.tavily_api_key:
            found.append("tavily")
        if self.brave_api_key:
            found.append("brave")
        if self.exa_api_key:
            found.append("exa")
        return found

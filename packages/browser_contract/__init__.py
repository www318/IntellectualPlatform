"""Browser 抓取的共享契约（dataclass 数据模型 + URL 安全校验）。

只依赖标准库，供 packages（Web Connector）与 services（Browser Runtime、
Web Search）共同引用；任何服务实现不得反向进入本包。
"""
from __future__ import annotations

from packages.browser_contract.schemas import (
    SUPPORTED_FORMATS,
    BrowserFetchRequest,
    BrowserFetchResult,
    MoliResult,
)
from packages.browser_contract.security import (
    ALLOWED_PORTS,
    ALLOWED_SCHEMES,
    MAX_URL_LENGTH,
    UnsafeURLError,
    assert_public_host,
    validate_fetch_url,
    validate_url,
)

__all__ = [
    "ALLOWED_PORTS",
    "ALLOWED_SCHEMES",
    "BrowserFetchRequest",
    "BrowserFetchResult",
    "MAX_URL_LENGTH",
    "MoliResult",
    "SUPPORTED_FORMATS",
    "UnsafeURLError",
    "assert_public_host",
    "validate_fetch_url",
    "validate_url",
]

"""Web Fetcher 的网络安全层 — compatibility re-export.

实现已下沉到 :mod:`packages.browser_contract.security`，这里保留历史导入路径
（``services.web_search.security``）与模块属性 ``socket``，供既有调用方和测试
的 monkeypatch 继续生效。
"""
from __future__ import annotations

import socket  # noqa: F401  # 测试通过 web_security.socket 注入 DNS 解析结果

from packages.browser_contract.security import (
    ALLOWED_PORTS,
    ALLOWED_SCHEMES,
    MAX_URL_LENGTH,
    UnsafeURLError,
    _is_blocked,
    assert_public_host,
    validate_fetch_url,
    validate_url,
)

__all__ = [
    "ALLOWED_PORTS",
    "ALLOWED_SCHEMES",
    "MAX_URL_LENGTH",
    "UnsafeURLError",
    "assert_public_host",
    "validate_fetch_url",
    "validate_url",
]

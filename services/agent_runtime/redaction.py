"""审计脱敏：tool_executions 与事件流共享的凭据屏蔽规则。

调用参数与工具结果落库前统一过这里，避免凭据进入审计主表；
规则与 ``durable.argument_snapshot`` 保持一致（token/secret/password/
api_key/authorization/credential/cookie 类键名整体屏蔽）。
"""
from __future__ import annotations

from typing import Any

SENSITIVE_MARKERS = (
    "token",
    "secret",
    "password",
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "cookie",
)

REDACTED = "[redacted]"


def _is_sensitive(key: str) -> bool:
    lowered = str(key or "").lower()
    return any(marker in lowered for marker in SENSITIVE_MARKERS)


def redact_json(value: Any, key: str = "") -> Any:
    """递归屏蔽敏感键名对应的值；其余原样返回。"""
    if key and _is_sensitive(key):
        return REDACTED
    if isinstance(value, dict):
        return {name: redact_json(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [redact_json(item, key) for item in value]
    return value

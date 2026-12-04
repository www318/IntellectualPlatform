"""Browser Runtime 的审计写入口。

复用 ``services.api.audit_log``，不另建审计表；拒绝路径带 ``dedupe_key``，
Temporal/工具重试不会把同一条拒绝事件写两遍。
"""
from __future__ import annotations

from typing import Any


def record_browser_audit(
    db,
    *,
    tenant_id: str,
    user_id: str | None,
    action: str,
    url: str,
    outcome: str,
    detail: dict[str, Any] | None = None,
    dedupe_key: str | None = None,
) -> str | None:
    from services.api.audit_log import record_security_event

    return record_security_event(
        db,
        tenant_id=tenant_id,
        event=action,
        outcome=outcome,
        actor=user_id,
        detail={"url": url, **(detail or {})},
        dedupe_key=dedupe_key,
    )

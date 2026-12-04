"""Agent / MCP 共用的浏览器工具分发入口。"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from services.agent_runtime.tools.browser.fetch import browser_fetch
from services.agent_runtime.tools.browser.extract import browser_extract
from services.agent_runtime.tools.browser.interact import browser_interact
from services.agent_runtime.tools.browser.navigate import browser_navigate
from services.agent_runtime.tools.browser.schemas import (
    BROWSER_EXTRACT,
    BROWSER_FETCH,
    BROWSER_INTERACT,
    BROWSER_NAVIGATE,
    BROWSER_TOOL_NAMES,
)

logger = logging.getLogger("ipx.browser_tools")


def _audit_detail(name: str, arguments: dict) -> dict:
    detail: dict[str, Any] = {"tool": name}
    for key in ("url", "session_id"):
        if key in arguments:
            detail[key] = str(arguments[key])[:500]
    if name == BROWSER_INTERACT and isinstance(arguments.get("action"), dict):
        detail["action_type"] = str(arguments["action"].get("type") or "")[:80]
    return detail


def _dedupe_key(tenant_id: str, name: str, arguments: dict) -> str:
    payload = json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str)
    return f"{tenant_id}:{name}:{hashlib.sha256(payload.encode()).hexdigest()[:16]}"


async def run_tool(
    name: str,
    arguments: dict,
    *,
    db=None,
    tenant_id: str | None = None,
    user_id: str | None = None,
) -> dict:
    if name not in BROWSER_TOOL_NAMES:
        raise ValueError(f"unknown browser tool: {name}")
    arguments = dict(arguments or {})
    if tenant_id:
        arguments["tenant_id"] = tenant_id
    try:
        if name == BROWSER_FETCH:
            result = await browser_fetch(**arguments)
        elif name == BROWSER_EXTRACT:
            result = await browser_extract(**arguments)
        elif name == BROWSER_NAVIGATE:
            result = await browser_navigate(**arguments)
        else:
            result = await browser_interact(**arguments)
    except Exception as error:
        if db is not None and tenant_id:
            from services.browser_runtime.audit import record_browser_audit

            record_browser_audit(
                db, tenant_id=tenant_id, user_id=user_id,
                action=f"browser.{name}.denied", url=str(arguments.get("url") or ""),
                outcome="denied", detail={**_audit_detail(name, arguments),
                                         "error": str(error)[:200]},
            )
        raise

    if db is not None and tenant_id and name in {BROWSER_NAVIGATE, BROWSER_INTERACT}:
        from services.browser_runtime.audit import record_browser_audit

        record_browser_audit(
            db, tenant_id=tenant_id, user_id=user_id,
            action=f"browser.{name}.allowed", url=str(arguments.get("url") or ""),
            outcome="allowed", detail=_audit_detail(name, arguments),
            dedupe_key=_dedupe_key(tenant_id, name, arguments),
        )
    return result

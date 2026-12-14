"""Run 的事件出口：先落库、再推流、顺带续租（拆分方案 PR 3）。

原来的 ``emit`` 是 ``execute_agent_run`` 里的闭包，同时依赖 auth、run、mode、
on_event 与续租。外提成工厂后，调用方显式传入这些依赖；``renew`` 的节流语义
仍由租约对象负责。
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from services.api.execution_events import append_run_event


def make_emit(
    *,
    tenant_id: str,
    run_id: str,
    user_id: str,
    mode: str,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None,
    lease,
) -> Callable[[dict[str, Any]], Awaitable[None]]:
    async def emit(event: dict[str, Any]) -> None:
        append_run_event(
            tenant_id, run_id, event,
            created_by=user_id, permission_mode=mode,
        )
        if on_event is not None:
            await on_event(event)
        await lease.renew()

    return emit

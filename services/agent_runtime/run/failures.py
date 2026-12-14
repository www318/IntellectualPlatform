"""把一次 Run 落到 ``failed`` 并记一条 ``error`` 事件的唯一入口。

拆分方案 PR 2：``execute_agent_run`` 里原来有 10 处重复的

    UPDATE agent_runs SET status='failed' ... → commit → 记 error 事件 → raise HTTPException

行为上的差别都收在本模块的参数里，不散在调用点：

* ``update_index``：是否同步 ``execution_runs``（恢复前的两道门要同步索引行）；
* ``event_detail`` / ``http_detail``：事件文本与 HTTP 详情可以有不同前缀（模型失败、
  插件声明非法、工具失败），也可以不截断（HTTP 详情历史上就不截断）；
* ``via_emit``：有的调用点用 ``append_run_event`` 直接落库（带 created_by 与
  permission_mode），有的经 ``emit`` 闭包（带 on_event 推流、事件里带 run_id）；
* ``extra_where``：外部 Harness 的失败不能覆盖已经取消或失败的运行。

调用方必须 ``await`` 本函数；它在抛错前不会返回。
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, NoReturn

from fastapi import HTTPException

from services.agent_runtime.core import RunState
from services.api.execution_events import append_run_event

DEFAULT_EVENT_LIMIT = 1000


async def fail_run(
    db,
    *,
    tenant_id: str,
    run_id: str,
    user_id: str,
    mode: str,
    message: str | None,
    http_status: int,
    http_detail: str | None = None,
    event_detail: str | None = None,
    update_index: bool = False,
    via_emit: bool = False,
    emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    event_run_id: bool = False,
    extra_where: str = "",
    cause: BaseException | None = None,
) -> NoReturn:
    """Mark the run failed, record one error event, then raise ``HTTPException``.

    ``message`` is written to ``agent_runs.error`` exactly as given (callers pass
    their own truncation, or ``None`` if the tool failure had no message).
    ``event_detail`` defaults to ``message``; ``http_detail`` defaults to
    ``message`` as well.
    """
    event_text = message if event_detail is None else event_detail
    detail = http_detail if http_detail is not None else message
    db.execute(
        "UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?"
        + (f" {extra_where}" if extra_where else ""),
        (RunState.FAILED.value, message, run_id),
    )
    if update_index:
        db.execute(
            "UPDATE execution_runs SET status='failed',completed_at=now() WHERE id=?",
            (run_id,),
        )
    db.commit()
    event: dict[str, Any] = {"type": "error", "detail": event_text}
    if event_run_id:
        event = {"type": "error", "run_id": run_id, "detail": event_text}
    if via_emit:
        if emit is None:
            raise RuntimeError("fail_run(via_emit=True) requires emit")
        await emit(event)
    else:
        append_run_event(
            tenant_id, run_id, event, created_by=user_id, permission_mode=mode,
        )
    raise HTTPException(http_status, detail) from cause

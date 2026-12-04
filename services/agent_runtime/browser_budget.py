"""BW-09-02：把浏览器任务的权威预算用量推送给桌面端。

网关是预算的唯一权威：Token 与成本的实际消耗记在 ``model_usage`` 与
``cost_entries``，桌面端只做记录、二次上限检查与展示。这里不新增状态表——
用量每次都从账本实时派生，sequence 用单调毫秒时间戳，桌面端只接受严格递增的
sequence，因此重复投递、乱序旧事件与重连后的旧快照都是幂等的。

事件契约（``browser-task.budget.updated``）::

    {
      "type": "browser-task.budget.updated",
      "task_id": "bt_...",
      "root_run_id": "run_...",
      "sequence": 18,
      "tokens": 12500,
      "cost_microusd": 32000,
      "steps": 8,
      "at": 1700000000000
    }

事件**不携带 limits**：预算上限只在桌面端任务创建时确定，网关无法借同步通道
抬高或压低上限（桌面端 ``browser_task_budget_snapshot`` 里的 limits 来自任务自身）。

失败语义：设备离线 / 超时只记日志并返回 ``delivered=False``，不抛出——预算推送
是旁路，不能让一次工具调用因为推送失败而被判失败。设备恢复后调用
:func:`publish` 会带着更大的 sequence 重新投递，桌面端据此覆盖旧值。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

logger = logging.getLogger("ipx.browser_budget")

#: 事件类型常量，桌面端与文档共用。
EVENT_TYPE = "browser-task.budget.updated"

#: 推送超时：预算同步是旁路，不能占用工具调用的时间预算。
PUSH_TIMEOUT_MS = 5_000

#: 成本以微美元为单位记账；账本里是 USD 金额。
_MICRO = 1_000_000

_sequence_lock = threading.Lock()
_last_sequence = 0


def next_sequence() -> int:
    """严格递增的 sequence。

    同一毫秒内多次推送时自增，避免两条事件 sequence 相同而被桌面端当作重复
    丢弃（丢弃本身是安全的，但会延迟一次用量更新）。
    """
    global _last_sequence
    with _sequence_lock:
        value = int(time.time() * 1000)
        if value <= _last_sequence:
            value = _last_sequence + 1
        _last_sequence = value
        return value


def run_usage(db, tenant_id: str, run_id: str | None) -> dict[str, int]:
    """从账本派生某个运行的权威用量。

    只统计 ``run_id`` 归属的记录；``run_id`` 为空时返回 0，避免把整个租户的
    用量误算到一个任务头上。成本只取 USD（成本账本按币种分列）。
    """
    if not tenant_id or not run_id:
        return {"tokens": 0, "cost_microusd": 0}
    tokens_row = db.execute(
        "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS spent "
        "FROM model_usage WHERE tenant_id=? AND run_id=?",
        (tenant_id, run_id),
    ).fetchone()
    cost_row = db.execute(
        "SELECT COALESCE(SUM(amount), 0) AS spent FROM cost_entries "
        "WHERE tenant_id=? AND execution_id=? AND currency='USD'",
        (tenant_id, run_id),
    ).fetchone()
    tokens = int((tokens_row["spent"] if tokens_row else 0) or 0)
    cost_usd = float((cost_row["spent"] if cost_row else 0) or 0)
    return {"tokens": max(0, tokens), "cost_microusd": max(0, int(round(cost_usd * _MICRO)))}


def build_event(task_id: str, root_run_id: str | None, usage: dict[str, int],
                steps: int = 0, sequence: int | None = None) -> dict[str, Any]:
    """构造一次预算事件（不含 limits）。"""
    return {
        "type": EVENT_TYPE,
        "task_id": task_id,
        "root_run_id": root_run_id or "",
        "sequence": sequence if sequence is not None else next_sequence(),
        "tokens": int(usage.get("tokens") or 0),
        "cost_microusd": int(usage.get("cost_microusd") or 0),
        "steps": max(0, int(steps or 0)),
        "at": int(time.time() * 1000),
    }


def publish(db, tenant_id: str, task_id: str, root_run_id: str | None,
            steps: int = 0, device_id: str | None = None,
            timeout_ms: int = PUSH_TIMEOUT_MS) -> dict[str, Any]:
    """把权威用量推给桌面端；设备不可用时只记录，不抛出。

    返回的事件里 ``delivered`` 说明这次投递是否成功，便于调用方决定是否重试。
    """
    from services.agent_runtime.device_tools import DeviceError, call_device_tool

    event = build_event(task_id, root_run_id, run_usage(db, tenant_id, root_run_id), steps)
    delivered = False
    try:
        call_device_tool(
            tenant_id, "browser_task_budget_sync", event, timeout_ms,
            run_id=root_run_id, device_id=device_id,
        )
        delivered = True
    except DeviceError as error:
        # 设备离线/超时：桌面端保留旧值，下次推送带更大的 sequence 覆盖。
        logger.info("budget push for %s not delivered: %s", task_id, error)
    except Exception:  # 推送是旁路，任何意外都不能影响主流程
        logger.warning("budget push for %s failed unexpectedly", task_id, exc_info=True)
    return {**event, "delivered": delivered}


def publish_from_tool_result(db, tenant_id: str, tool_name: str, result: Any,
                             device_id: str | None = None) -> dict[str, Any] | None:
    """从 ``browser_task_*`` 工具结果里取出任务标识并推送。

    无法识别任务（例如 list / 错误结果）时返回 None，不做推送。
    """
    if not str(tool_name or "").startswith("browser_task_"):
        return None
    if not isinstance(result, dict):
        return None
    task = result.get("task")
    if not isinstance(task, dict):
        return None
    task_id = str(task.get("id") or "").strip()
    if not task_id:
        return None
    root_run_id = str(task.get("rootRunId") or task.get("root_run_id") or "").strip() or None
    steps = task.get("completedSteps")
    return publish(
        db, tenant_id, task_id, root_run_id,
        steps=int(steps) if isinstance(steps, int) else 0,
        device_id=device_id,
    )

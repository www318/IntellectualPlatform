"""HTTP 侧访问协作工作流的客户端。

HTTP 进程不持有协作状态，只做三件事：启动工作流、发信号、查状态。这样
API 可以随意扩缩容，重启也不会丢掉正在跑的协作。
"""
from __future__ import annotations

import asyncio
import os
from typing import Any

from temporalio.client import Client

from services.team.engine import temporal_enabled  # noqa: F401  引擎开关的唯一实现
from services.team.workflow import (
    TASK_QUEUE,
    CollaborationRequest,
    CollaborationWorkflow,
    workflow_id_for,
)

DEFAULT_ADDRESS = "temporal:7233"


class CollaborationWorkflowMissing(LookupError):
    """查询/发信号的协作不存在（工作流已结束且被清理）。"""


def task_queue() -> str:
    return os.getenv("IPX_COLLABORATION_TASK_QUEUE", TASK_QUEUE)


async def connect() -> Client:
    return await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", DEFAULT_ADDRESS))


async def start_collaboration(run: dict[str, Any], *, actor: str = "",
                              task_timeout_seconds: int = 3600,
                              max_duration_seconds: int = 6 * 3600) -> str:
    client = await connect()
    run_id = str(run["run_id"])
    await client.start_workflow(
        CollaborationWorkflow.run,
        CollaborationRequest(
            run=run,
            task_timeout_seconds=task_timeout_seconds,
            max_duration_seconds=max_duration_seconds,
            actor=actor,
        ),
        id=workflow_id_for(run_id),
        task_queue=task_queue(),
    )
    return run_id


async def state(run_id: str) -> dict[str, Any]:
    client = await connect()
    handle = client.get_workflow_handle(workflow_id_for(run_id))
    try:
        return await handle.query(CollaborationWorkflow.state)
    except Exception as error:  # 工作流不存在时 SDK 抛 RPCError
        if "not found" in str(error).lower():
            raise CollaborationWorkflowMissing(f"collaboration {run_id} not found") from error
        raise


async def send(run_id: str, signal: str, *args: Any) -> None:
    client = await connect()
    handle = client.get_workflow_handle(workflow_id_for(run_id))
    try:
        await handle.signal(signal, *args)
    except Exception as error:
        if "not found" in str(error).lower():
            raise CollaborationWorkflowMissing(f"collaboration {run_id} not found") from error
        raise


async def await_command(run_id: str, command_id: str, *, timeout: float = 2.0,
                        interval: float = 0.05) -> dict[str, str]:
    """等待工作流确认某条命令的执行结果。

    信号是单向的，HTTP 想知道「这条命令是被接受还是被拒绝」只能回查。轮询
    上限远小于请求超时：拿不到结果就返回 pending，让客户端稍后查状态。
    """
    waited = 0.0
    while True:
        snapshot = await state(run_id)
        result = snapshot.get("command_results", {}).get(command_id)
        if result is not None:
            return result
        if waited >= timeout:
            return {"ok": "unknown", "kind": "pending", "message": ""}
        await asyncio.sleep(interval)
        waited += interval

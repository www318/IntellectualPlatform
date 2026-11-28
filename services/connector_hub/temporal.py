"""启动 Connector Hub 的 Temporal 工作流（手动或 cron）。

API 的 ``sync-async`` 使用一次性工作流；运维脚本可传 ``--cron`` 创建周期执行：
Temporal 会在每次运行结束后按 cron 再次调度同一个 workflow id。
"""
from __future__ import annotations

import os
import uuid

from temporalio.client import Client

from services.connector_hub.workflow import TASK_QUEUE, ConnectorSyncWorkflow


async def start_connector_sync(tenant_id: str, data_source_id: str, *, cron: str = "") -> str:
    client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
    workflow_id = f"connector-sync-{data_source_id}" + ("" if cron else f"-{uuid.uuid4().hex[:8]}")
    await client.start_workflow(
        ConnectorSyncWorkflow.run,
        args=[tenant_id, data_source_id],
        id=workflow_id,
        task_queue=TASK_QUEUE,
        cron_schedule=cron or None,
    )
    return workflow_id

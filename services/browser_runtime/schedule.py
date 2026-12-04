"""启动一次性或 cron Web Crawl 工作流。"""
from __future__ import annotations

import os
import uuid

from temporalio.client import Client

from services.browser_runtime.workflow import TASK_QUEUE, WebCrawlWorkflow


async def start_web_crawl(tenant_id: str, data_source_id: str, *, cron: str = "") -> str:
    client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
    workflow_id = f"web-crawl-{data_source_id}" + ("" if cron else f"-{uuid.uuid4().hex[:8]}")
    await client.start_workflow(
        WebCrawlWorkflow.run,
        args=[tenant_id, data_source_id],
        id=workflow_id,
        task_queue=os.getenv("IPX_WEB_CRAWL_TASK_QUEUE", TASK_QUEUE),
        cron_schedule=cron or None,
    )
    return workflow_id

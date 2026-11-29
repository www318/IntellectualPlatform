"""协作工作流 Worker。

与其它 Temporal worker 一致：连不上就重试，避免容器启动顺序造成的假失败。
"""
from __future__ import annotations

import asyncio
import logging
import os

from temporalio.client import Client
from temporalio.worker import Worker

from services.team.activities import persist_collaboration_snapshot
from services.team.workflow import TASK_QUEUE, CollaborationWorkflow


async def main() -> None:
    client = None
    for attempt in range(60):
        try:
            client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
            break
        except Exception:
            logging.warning("Temporal is not ready; collaboration worker retry %d/60", attempt + 1)
            await asyncio.sleep(2)
    if client is None:
        raise RuntimeError("Temporal did not become ready")
    await Worker(
        client,
        task_queue=os.getenv("IPX_COLLABORATION_TASK_QUEUE", TASK_QUEUE),
        workflows=[CollaborationWorkflow],
        activities=[persist_collaboration_snapshot],
    ).run()


if __name__ == "__main__":
    asyncio.run(main())

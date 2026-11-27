from __future__ import annotations

import asyncio
import os

from temporalio.client import Client
from temporalio.worker import Worker

from services.approval_workflow.workflow import ApprovalWorkflow


async def main() -> None:
    client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
    worker = Worker(client, task_queue=os.getenv("IPX_TEMPORAL_TASK_QUEUE", "ipx-approvals"), workflows=[ApprovalWorkflow])
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())

from __future__ import annotations

import asyncio
import logging
import os

from temporalio.client import Client
from temporalio.worker import Worker

from services.approval_workflow.workflow import ApprovalWorkflow
from services.approval_workflow.activities import finish_approval, resume_agent_run


async def main() -> None:
    client = None
    for attempt in range(60):
        try:
            client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
            break
        except Exception:
            logging.warning("Temporal is not ready; approval worker retry %d/60", attempt + 1)
            await asyncio.sleep(2)
    if client is None:
        raise RuntimeError("Temporal did not become ready within two minutes")
    worker = Worker(client, task_queue=os.getenv("IPX_TEMPORAL_TASK_QUEUE", "ipx-approvals"), workflows=[ApprovalWorkflow], activities=[finish_approval, resume_agent_run])
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())

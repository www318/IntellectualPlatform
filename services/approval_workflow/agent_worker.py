from __future__ import annotations

import asyncio
import logging
import os

from temporalio.client import Client
from temporalio.worker import Worker

from services.approval_workflow.agent_workflow import AgentRunWorkflow, execute_agent_activity


async def main() -> None:
    client = None
    for attempt in range(60):
        try:
            client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
            break
        except Exception:
            logging.warning("Temporal is not ready; Agent worker retry %d/60", attempt + 1)
            await asyncio.sleep(2)
    if client is None:
        raise RuntimeError("Temporal did not become ready within two minutes")
    await Worker(
        client, task_queue=os.getenv("IPX_AGENT_TASK_QUEUE", "ipx-agent-runs"),
        workflows=[AgentRunWorkflow], activities=[execute_agent_activity],
    ).run()


if __name__ == "__main__":
    asyncio.run(main())

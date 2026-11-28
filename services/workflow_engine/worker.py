from __future__ import annotations

import asyncio
import logging
import os

from temporalio.client import Client
from temporalio.worker import Worker

from services.workflow_engine.dag_activities import DagWorkflow, execute_dag_node, compensate_dag_node, _mark_workflow_status


async def main() -> None:
    client = None
    for attempt in range(60):
        try:
            client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
            break
        except Exception:
            logging.warning("Temporal is not ready; workflow worker retry %d/60", attempt + 1)
            await asyncio.sleep(2)
    if client is None:
        raise RuntimeError("Temporal did not become ready")
    await Worker(client, task_queue="ipx-dag-workflows", workflows=[DagWorkflow], activities=[execute_dag_node, compensate_dag_node, _mark_workflow_status]).run()


if __name__ == "__main__":
    asyncio.run(main())

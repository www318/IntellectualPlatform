"""Temporal Worker：WebCrawlWorkflow + crawl_web_source。"""
from __future__ import annotations

import asyncio
import logging
import os

from temporalio.client import Client
from temporalio.worker import Worker

from services.browser_runtime.activities import crawl_web_source
from services.browser_runtime.workflow import TASK_QUEUE, WebCrawlWorkflow

logger = logging.getLogger("ipx.browser_runtime.worker")


async def main() -> None:
    address = os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233")
    client = await Client.connect(address)
    worker = Worker(
        client,
        task_queue=os.getenv("IPX_WEB_CRAWL_TASK_QUEUE", TASK_QUEUE),
        workflows=[WebCrawlWorkflow],
        activities=[crawl_web_source],
    )
    logger.info("web crawl worker started task_queue=%s", worker.task_queue)
    await worker.run()


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("IPX_LOG_LEVEL", "INFO"))
    asyncio.run(main())

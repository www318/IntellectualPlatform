"""Connector Hub Temporal Worker。

启动：``python -m services.connector_hub.worker``（Compose profile: workflow）。
"""
from __future__ import annotations

import asyncio
import logging
import os

from temporalio.client import Client
from temporalio.worker import Worker

from services.connector_hub.activities import sync_connector_data_source
from services.connector_hub.workflow import TASK_QUEUE, ConnectorSyncWorkflow
from services.api.secrets import validate_startup


async def main() -> None:
    # 只有 OAuth 连接器需要 IPX_SECRET_KEY（令牌加解密，见 oauth_service）。
    # 放在 Temporal 重连循环之前：strict 模式下缺密钥直接退出，而不是重试 60 次。
    validate_startup(required=("IPX_SECRET_KEY",))
    client = None
    for attempt in range(60):
        try:
            client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
            break
        except Exception:
            logging.warning("Temporal is not ready; connector worker retry %d/60", attempt + 1)
            await asyncio.sleep(2)
    if client is None:
        raise RuntimeError("Temporal did not become ready")
    logging.info("connector worker listening task_queue=%s", TASK_QUEUE)
    await Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=[ConnectorSyncWorkflow],
        activities=[sync_connector_data_source],
    ).run()


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    asyncio.run(main())

"""Web Crawl Activity：执行 connector 同步并写入审计。

文档去重仍然由 DatabaseSink + SyncEngine 的内容哈希保证；``crawl_version``
来自 workflow run id，重试不会生成新的 crawl_version，也不会重复创建文档版本。
"""
from __future__ import annotations

import asyncio
import logging

from temporalio import activity

from services.connector_hub.service import run_sync

logger = logging.getLogger("ipx.browser_runtime.activity")


@activity.defn(name="crawl_web_source")
async def crawl_web_source(tenant_id: str, data_source_id: str, crawl_version: str = "") -> dict:
    from services.api.database import connect

    db = connect(tenant_id)
    try:
        outcome = await asyncio.to_thread(run_sync, db, tenant_id, data_source_id)
        logger.info(
            "web crawl completed tenant=%s source=%s version=%s status=%s",
            tenant_id, data_source_id, crawl_version, outcome.status,
        )
        return {
            "tenant_id": tenant_id,
            "data_source_id": data_source_id,
            "crawl_version": crawl_version,
            "run_id": outcome.run_id,
            "status": outcome.status,
            "report": outcome.report.to_dict(),
        }
    finally:
        db.close()

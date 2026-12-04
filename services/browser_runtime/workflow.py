"""Web Crawl Workflow：复用 Temporal 管理重试、恢复与定时调度。"""
from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

TASK_QUEUE = "ipx-web-crawl"


@workflow.defn
class WebCrawlWorkflow:
    @workflow.run
    async def run(self, tenant_id: str, data_source_id: str, crawl_version: str = "") -> dict:
        info = workflow.info()
        version = crawl_version or f"{info.workflow_id}:{info.run_id}"
        return await workflow.execute_activity(
            "crawl_web_source",
            args=[tenant_id, data_source_id, version],
            start_to_close_timeout=timedelta(minutes=30),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )

"""Temporal 工作流：把一次数据源同步放到独立任务队列。"""
from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

TASK_QUEUE = "ipx-connector-sync"


@workflow.defn
class ConnectorSyncWorkflow:
    @workflow.run
    async def run(self, tenant_id: str, data_source_id: str) -> dict:
        return await workflow.execute_activity(
            "sync_connector_data_source",
            args=[tenant_id, data_source_id],
            start_to_close_timeout=timedelta(minutes=30),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )

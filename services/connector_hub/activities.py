"""Connector Hub 的 Temporal activity。

Activity 只负责建立租户连接并调用服务层；同步语义全部在 ``SyncEngine``，
因此重试是安全的（Sink 幂等 + 状态只在成功后推进）。
"""
from __future__ import annotations

from temporalio import activity

from services.api.database import connect, initialize
from services.connector_hub.service import run_sync


@activity.defn(name="sync_connector_data_source")
async def sync_connector_data_source(tenant_id: str, data_source_id: str) -> dict:
    initialize()
    db = connect(tenant_id)
    try:
        outcome = run_sync(db, tenant_id, data_source_id)
        return {
            "run_id": outcome.run_id,
            "status": outcome.status,
            "report": outcome.report.to_dict(),
        }
    finally:
        db.close()

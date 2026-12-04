"""Web 来源的 Temporal 调度：复用 Connector Hub 的 cron 工作流。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class WebSourceSchedule:
    tenant_id: str
    data_source_id: str
    cron: str


async def schedule_web_source(schedule: WebSourceSchedule) -> str:
    from services.connector_hub.temporal import start_connector_sync

    return await start_connector_sync(
        schedule.tenant_id, schedule.data_source_id, cron=schedule.cron,
    )

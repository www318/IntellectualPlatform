"""Temporal ownership of queued Agent runs; each retry reopens saved state."""
from __future__ import annotations

import asyncio
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy


@activity.defn
async def execute_agent_activity(run_id: str, tenant_id: str, user_id: str, kb_id: str) -> str:
    from services.api.database import connect
    from services.api.main import QueryRequest, execute_agent_run

    stop = asyncio.Event()

    async def heartbeat() -> None:
        while not stop.is_set():
            activity.heartbeat(run_id)
            try:
                await asyncio.wait_for(stop.wait(), timeout=20)
            except asyncio.TimeoutError:
                continue

    task = asyncio.create_task(heartbeat())
    db = connect(tenant_id)
    try:
        row = db.execute(
            "SELECT question,agent_id,status FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=? AND knowledge_base_id=?",
            (run_id, tenant_id, user_id, kb_id),
        ).fetchone()
        if not row:
            raise RuntimeError("Queued Agent run is unavailable")
        if row["status"] == "completed":
            return "completed"
        result = await execute_agent_run(
            kb_id, QueryRequest(question=row["question"], agent_id=row["agent_id"]),
            {"tenant": tenant_id, "sub": user_id}, db, existing_run_id=run_id,
        )
        return result["status"]
    finally:
        stop.set()
        await task
        db.close()


@workflow.defn
class AgentRunWorkflow:
    @workflow.run
    async def run(self, run_id: str, tenant_id: str, user_id: str, kb_id: str) -> str:
        return await workflow.execute_activity(
            execute_agent_activity, args=[run_id, tenant_id, user_id, kb_id],
            start_to_close_timeout=timedelta(hours=2),
            heartbeat_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )

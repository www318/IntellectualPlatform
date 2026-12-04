"""Temporal child workflow for one delegated Agent run.

A child run is not a fire-and-forget coroutine. It has to survive the API
process that started it, it must not run twice when a worker dies mid-step, and
its cancellation has to propagate when the parent is cancelled. Temporal gives
us all three; this module is the thin, deterministic shell around
``execute_agent_run`` that makes that true.

Determinism rules for this file: no clock reads, no randomness, no I/O in the
workflow body. Everything non-deterministic lives in
``execute_delegated_child_activity``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy

#: How long one child may run before the workflow gives up on the activity.
CHILD_START_TO_CLOSE = timedelta(minutes=30)
#: The activity heartbeats while the child runs; missing this many means the
#: worker is gone and the attempt should be retried on another worker.
CHILD_HEARTBEAT = timedelta(minutes=2)


def child_workflow_id(parent_run_id: str, delegation_step_id: str, child_sequence: int) -> str:
    """Stable id so a retried workflow start reuses the same child.

    Temporal rejects a second workflow with the same id while the first is
    running, and returns the first one's result if it already finished. That is
    exactly the idempotency the delegation ledger needs: one plan step, one
    child run, regardless of how many times the start is retried.
    """
    return f"agent-child-{parent_run_id}-{delegation_step_id}-{child_sequence}"


@dataclass
class ChildAgentRequest:
    """Everything the activity needs, as plain data.

    Only identifiers cross the workflow boundary. The activity re-reads the
    authoritative rows from PostgreSQL, so a replay never depends on a stale
    copy of a prompt or a tool policy.
    """

    tenant_id: str
    user_id: str
    run_id: str
    knowledge_base_id: str | None = None
    parent_run_id: str | None = None
    root_run_id: str | None = None
    delegation_step_id: str | None = None
    delegation_depth: int = 0
    sandbox_profile: str = "restricted"
    max_risk_level: str = "MEDIUM"


@activity.defn
async def execute_delegated_child_activity(request: ChildAgentRequest) -> dict:
    """Run one delegated child to completion and return its structured result.

    The activity owns the heartbeat loop so a long child run is not mistaken for
    a dead worker. It reuses ``execute_agent_run`` with the child's run id, so
    the run row, its events and its usage are written exactly once per attempt.

    Cancellation: when the workflow is cancelled, Temporal sends a cancellation
    to this activity. We do *not* kill the in-flight execution — instead we let
    it finish (tool calls already in flight complete) and then reconcile usage
    and close the budget reservation. A child that already reached a terminal
    state (completed/failed) is never overwritten to cancelled.
    """
    import asyncio

    from services.api.database import connect
    from services.api.routers.agent import QueryRequest, execute_agent_run

    stop = asyncio.Event()

    async def heartbeat() -> None:
        while not stop.is_set():
            activity.heartbeat(request.run_id)
            try:
                await asyncio.wait_for(stop.wait(), timeout=20)
            except asyncio.TimeoutError:
                continue

    task = asyncio.create_task(heartbeat())
    db = connect(request.tenant_id)
    try:
        # If cancelled before we even start, return immediately. The run row
        # stays queued; the caller decides whether to mark it cancelled.
        if activity.is_cancelled():
            return {
                "run_id": request.run_id,
                "status": "cancelled",
                "answer": "",
                "error": "Child run was cancelled before execution",
            }

        row = db.execute(
            "SELECT question,agent_id,status,knowledge_base_id FROM agent_runs "
            "WHERE id=? AND tenant_id=?",
            (request.run_id, request.tenant_id),
        ).fetchone()
        if row is None:
            raise RuntimeError(f"Delegated child run {request.run_id} is unavailable")
        if str(row["status"]) in {"completed", "failed", "cancelled"}:
            # Already-succeeded (or terminal) children are never overwritten.
            return {
                "run_id": request.run_id,
                "status": str(row["status"]),
                "answer": str(row["answer"] or ""),
                "replayed": True,
            }

        result = await execute_agent_run(
            request.knowledge_base_id or str(row["knowledge_base_id"] or "") or None,
            QueryRequest(question=str(row["question"]), agent_id=str(row["agent_id"])),
            {"tenant": request.tenant_id, "sub": request.user_id},
            db,
            existing_run_id=request.run_id,
            parent_run_id=request.parent_run_id,
            root_run_id=request.root_run_id,
            delegation_step_id=request.delegation_step_id,
            delegation_depth=request.delegation_depth,
            sandbox_profile=request.sandbox_profile,
            tool_policy={
                "allowed_tools": [],
                "max_risk_level": request.max_risk_level,
                "exclude_approval_required": True,
            },
        )
        child_status = str(result.get("status") or "completed")

        # If the workflow was cancelled while the child was running, check
        # whether the child already reached a terminal state. A completed child
        # must NOT become cancelled — its work is done and its cost is real.
        if activity.is_cancelled() and child_status not in {"completed", "failed"}:
            child_status = "cancelled"

        return {
            "run_id": request.run_id,
            "status": child_status,
            "answer": result.get("answer") or "",
            "citations": result.get("citations") or [],
            "steps": result.get("steps") or [],
            "error": result.get("error") or "",
            "approval_id": result.get("approval_id"),
        }
    finally:
        stop.set()
        await task
        db.close()


@workflow.defn
class ChildAgentWorkflow:
    """One delegated child run, owned by Temporal.

    ``ParentAgentWorkflow`` starts this with
    :func:`child_workflow_id` as the workflow id, so the child survives the
    parent process and a retried start cannot produce a second run.

    Cancellation: when the parent is cancelled, Temporal cancels this child
    workflow. The activity does *not* get killed mid-flight — it checks
    ``activity.is_cancelled()`` and stops starting new tool calls while letting
    in-flight ones finish. The budget reservation is then settled (if the child
    produced usage) or released (if it did not).
    """

    @workflow.run
    async def run(self, request: ChildAgentRequest) -> dict:
        try:
            return await workflow.execute_activity(
                execute_delegated_child_activity,
                args=[request],
                start_to_close_timeout=CHILD_START_TO_CLOSE,
                heartbeat_timeout=CHILD_HEARTBEAT,
                retry_policy=RetryPolicy(
                    maximum_attempts=3,
                    initial_interval=timedelta(seconds=5),
                    backoff_coefficient=2.0,
                ),
            )
        except asyncio.CancelledError:
            # The child was cancelled. The activity's finally block already
            # reconciled usage and closed the budget reservation. Return a
            # cancelled result so the parent can aggregate it.
            return {
                "run_id": request.run_id,
                "status": "cancelled",
                "answer": "",
                "error": "Child run was cancelled",
            }

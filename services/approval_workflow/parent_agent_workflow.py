"""Temporal parent workflow: plan a task and run its delegate steps as children.

The parent owns the shape of the task tree. It does not execute tools itself:
planning, result aggregation and finalisation are activities, and every
delegate step becomes a child workflow whose id is derived from
``(parent_run_id, delegation_step_id, child_sequence)``. That makes the whole
tree restartable — a worker crash replays the parent's history and re-attaches
to children that already ran instead of spawning duplicates.

Determinism rules: no clock, no randomness, no I/O in the workflow body. The
parallel fan-out uses ``asyncio.gather`` over ``execute_child_workflow`` calls,
which Temporal records as separate commands and can therefore replay exactly.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from temporalio import activity, workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from services.approval_workflow.child_agent_workflow import (
        ChildAgentRequest,
        ChildAgentWorkflow,
        child_workflow_id,
    )

TASK_QUEUE = "ipx-agent-runs"
WORKFLOW_NAME = "ParentAgentWorkflow"

PLAN_TIMEOUT = timedelta(minutes=5)
AGGREGATE_TIMEOUT = timedelta(minutes=5)
#: A parent may not run forever even if children keep succeeding.
PARENT_START_TO_CLOSE = timedelta(hours=6)


def parent_workflow_id(root_run_id: str) -> str:
    return f"agent-parent-{root_run_id}"


@dataclass
class ParentAgentRequest:
    """What the parent needs to run; identifiers only."""

    tenant_id: str
    user_id: str
    run_id: str
    root_run_id: str
    knowledge_base_id: str | None = None
    question: str = ""
    agent_id: str = ""
    max_parallel: int = 4
    max_depth: int = 1


@dataclass
class PlanStepSpec:
    """One step of the parent's plan as it crosses the workflow boundary."""

    step_id: str
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    description: str = ""


@activity.defn
async def build_delegation_plan_activity(request: ParentAgentRequest) -> list[dict]:
    """Turn the parent's question into a plan, keeping only delegate steps.

    Non-delegate steps are left to the parent's own ``execute_agent_run``; this
    workflow only orchestrates the steps that spawn children.
    """
    from services.api.database import connect
    from services.agent_runtime.delegation import DelegateStep, DelegateStepError

    db = connect(request.tenant_id)
    try:
        row = db.execute(
            "SELECT question,agent_id FROM agent_runs WHERE id=? AND tenant_id=?",
            (request.run_id, request.tenant_id),
        ).fetchone()
        question = request.question or (str(row["question"]) if row else "")
        steps: list[dict] = []
        # The parent's plan is produced by the same planner the REST path uses.
        # We only keep steps that are legal delegate steps so a malformed LLM
        # output can never reach the child-spawning code.
        try:
            from services.agent_runtime.planner import build_plan
            from services.agent_runtime.capabilities import resolve_tools

            tools = resolve_tools(
                db, request.tenant_id,
                agent_id=request.agent_id or (str(row["agent_id"]) if row else None),
            )
            plan = build_plan(question, tools)
            for step in plan.steps:
                if not str(step.tool).startswith("delegate"):
                    continue
                try:
                    spec = DelegateStep.from_arguments(step.step_id, step.arguments)
                except DelegateStepError:
                    continue
                steps.append({
                    "step_id": spec.id,
                    "tool": step.tool,
                    "arguments": dict(step.arguments),
                    "depends_on": list(step.depends_on),
                    "description": step.description,
                    "target_agent_id": spec.target_agent_id,
                    "task": spec.task,
                    "timeout_seconds": spec.timeout_seconds,
                })
        except Exception as error:  # noqa: BLE001 - planning is best-effort here
            activity.logger.warning("parent plan build failed: %s", error)
        return steps
    finally:
        db.close()


@activity.defn
async def aggregate_children_activity(
    request: ParentAgentRequest, child_results: list[dict]
) -> dict:
    """Merge child results into the parent run's final answer.

    A partial success is not a failure: the parent keeps the results it has,
    says plainly which child failed, and returns what is still useful. That is
    what makes a multi-Agent task debuggable instead of all-or-nothing.
    """
    from services.api.database import connect

    succeeded = [item for item in child_results if str(item.get("status")) == "completed"]
    failed = [item for item in child_results if str(item.get("status")) not in {"completed", "replayed"}]

    lines: list[str] = []
    for item in child_results:
        label = str(item.get("target_agent_name") or item.get("run_id") or "child")
        status = str(item.get("status") or "")
        if status in {"completed", "replayed"}:
            lines.append(f"[{label}] {str(item.get('answer') or '')[:2000]}")
        else:
            lines.append(f"[{label}] 未完成（{status}）：{str(item.get('error') or '')[:500]}")

    if succeeded and not failed:
        final_status = "completed"
    elif succeeded:
        final_status = "partially_succeeded"
    else:
        final_status = "failed"

    answer = "\n\n".join(lines) if lines else "没有子任务结果。"
    if failed:
        answer += f"\n\n（{len(failed)} 个子任务未完成，详见各子运行事件。）"

    db = connect(request.tenant_id)
    try:
        db.execute(
            "UPDATE agent_runs SET status=?,answer=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=?",
            (
                "completed" if final_status != "failed" else "failed",
                answer,
                "" if final_status != "failed" else f"{len(failed)} child run(s) failed",
                request.run_id,
                request.tenant_id,
            ),
        )
        db.commit()
    finally:
        db.close()

    return {
        "status": final_status,
        "answer": answer,
        "children": child_results,
        "succeeded": len(succeeded),
        "failed": len(failed),
    }


@activity.defn
async def finalize_parent_activity(request: ParentAgentRequest, summary: dict) -> None:
    """Record terminal state and emit the parent's closing event."""
    from services.api.database import connect
    from services.api.execution_events import append_run_event

    db = connect(request.tenant_id)
    try:
        append_run_event(
            request.tenant_id,
            request.run_id,
            {
                "type": "done",
                "status": summary.get("status"),
                "succeeded": summary.get("succeeded"),
                "failed": summary.get("failed"),
            },
            created_by=request.user_id,
        )
        db.commit()
    finally:
        db.close()


def _levels(steps: list[dict]) -> list[list[dict]]:
    """Kahn layering over ``depends_on`` so independent children run together.

    Kept as a plain function so it is testable without Temporal. A cycle or an
    unknown dependency drops the offending step rather than hanging the parent.
    """
    pending = {str(step["step_id"]): step for step in steps}
    done: set[str] = set()
    levels: list[list[dict]] = []
    while pending:
        ready = [
            step for step in pending.values()
            if all(dep in done or dep not in pending for dep in step.get("depends_on") or [])
        ]
        if not ready:
            # Remaining steps are cyclic or depend on something that will never
            # arrive; dropping them keeps the parent from spinning forever.
            break
        for step in ready:
            done.add(str(step["step_id"]))
            pending.pop(str(step["step_id"]), None)
        levels.append(ready)
    return levels


@workflow.defn
class ParentAgentWorkflow:
    """Plan, fan out delegate steps to child workflows, then aggregate.

    Cancellation: when this workflow is cancelled, Temporal cancels all child
    workflows. Children that already completed keep their results — a succeeded
    child is never overwritten to cancelled. The aggregation step runs even on
    cancellation so the parent's final answer reflects what was accomplished.
    """

    @workflow.run
    async def run(self, request: ParentAgentRequest) -> dict:
        plan = await workflow.execute_activity(
            build_delegation_plan_activity,
            args=[request],
            start_to_close_timeout=PLAN_TIMEOUT,
            retry_policy=RetryPolicy(maximum_attempts=2),
        )
        if not plan:
            return {"status": "completed", "answer": "", "children": []}

        child_results: list[dict] = []
        seq = 0
        try:
            for level in _levels(plan):
                batch: list[Any] = []
                for step in level:
                    seq += 1
                    target = str(step.get("target_agent_id") or "")
                    if not target:
                        child_results.append({
                            "step_id": step.get("step_id"),
                            "status": "failed",
                            "error": "delegate step has no target Agent",
                        })
                        continue
                    child_request = ChildAgentRequest(
                        tenant_id=request.tenant_id,
                        user_id=request.user_id,
                        run_id="",  # assigned by the child creation activity below
                        knowledge_base_id=request.knowledge_base_id,
                        parent_run_id=request.run_id,
                        root_run_id=request.root_run_id,
                        delegation_step_id=str(step.get("step_id")),
                        delegation_depth=min(request.max_depth, 4),
                    )
                    batch.append(
                        self._run_child(request, step, child_request, seq)
                    )
                if batch:
                    child_results.extend(await asyncio.gather(*batch))
        except asyncio.CancelledError:
            # Parent was cancelled. Collect whatever child results are
            # available and aggregate them. Children that already completed
            # keep their results — a succeeded child is never overwritten.
            pass

        # Aggregate even on cancellation so the parent's final answer reflects
        # what was accomplished before the cancellation.
        summary = await workflow.execute_activity(
            aggregate_children_activity,
            args=[request, child_results],
            start_to_close_timeout=AGGREGATE_TIMEOUT,
            retry_policy=RetryPolicy(maximum_attempts=2),
        )
        await workflow.execute_activity(
            finalize_parent_activity,
            args=[request, summary],
            start_to_close_timeout=AGGREGATE_TIMEOUT,
            retry_policy=RetryPolicy(maximum_attempts=2),
        )
        return summary

    async def _run_child(
        self,
        request: ParentAgentRequest,
        step: dict,
        child_request: ChildAgentRequest,
        sequence: int,
    ) -> dict:
        """Start one child workflow with a stable id and normalise its result."""
        # The child run row is created here (idempotently) so the workflow id and
        # the run id refer to the same work even across retries.
        child_request.run_id = await workflow.execute_activity(
            reserve_child_run_activity,
            args=[request, step, sequence],
            start_to_close_timeout=timedelta(minutes=1),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )
        workflow_id = child_workflow_id(request.run_id, str(step.get("step_id")), sequence)
        try:
            result = await workflow.execute_child_workflow(
                ChildAgentWorkflow.run,
                args=[child_request],
                id=workflow_id,
                task_queue=TASK_QUEUE,
            )
        except Exception as error:  # noqa: BLE001 - a child failure is a result
            return {
                "step_id": step.get("step_id"),
                "run_id": child_request.run_id,
                "target_agent_name": step.get("description") or "",
                "status": "failed",
                "error": str(error)[:500],
            }
        return {
            "step_id": step.get("step_id"),
            "run_id": child_request.run_id,
            "target_agent_name": step.get("description") or "",
            **(result or {}),
        }


@activity.defn
async def reserve_child_run_activity(
    request: ParentAgentRequest, step: dict, sequence: int
) -> str:
    """Create the child run + budget reservation + outbox event atomically.

    Uses ``create_delegation()`` so the child run, any budget reservation and
    the outbox event commit in one transaction. The dispatcher will pick up
    the outbox event and start the child workflow as a safety net; the parent
    workflow's ``execute_child_workflow`` is the primary path.

    Doing this in an activity (rather than in the workflow body) keeps the
    workflow deterministic while still guaranteeing one row per
    ``(parent, step, sequence)`` thanks to the V096 unique index.
    """
    from services.api.database import connect
    from services.agent_runtime.delegation import (
        DelegateStep,
        DelegateStepError,
        create_delegation,
    )

    db = connect(request.tenant_id)
    try:
        try:
            spec = DelegateStep.from_arguments(
                str(step.get("step_id")), step.get("arguments") or {}, child_sequence=sequence,
            )
        except DelegateStepError as error:
            raise RuntimeError(str(error)) from error
        record = create_delegation(
            db,
            tenant_id=request.tenant_id,
            user_id=request.user_id,
            parent_run_id=request.run_id,
            root_run_id=request.root_run_id,
            parent_agent_id=request.agent_id,
            parent_depth=0,
            step=spec,
            kb_id=request.knowledge_base_id,
        )
        return record.child_run_id
    finally:
        db.close()

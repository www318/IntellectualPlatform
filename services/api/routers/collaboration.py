"""IPX Team：多 Agent 协作运行（docs/project.md §7）。

HTTP 只负责「把一次目标拆成任务图、推进任务、收评审结论」，模型拆解与
Agent 执行都在服务层。任务状态由领域对象校验，路由不重复实现状态机。
"""
from __future__ import annotations

from functools import partial
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from services.api import collaboration_executions, collaboration_store
from services.api.collaboration_reconcile import reconcile as reconcile_execution
from services.api.collaboration_store import CollaborationConflict, CollaborationNotFound
from services.api.database import get_db
from services.api.routers.collaboration_models import (
    CollaborationCreate,
    ReconcileBody,
    ReviewBody,
    TaskFailureBody,
    TaskResultBody,
    assign_agents,
    compile_graph,
    new_run,
    view,
)
from services.api.routers.common import audit, require_admin
from services.api.security import current_user
from services.team import CollaborationRun, GraphError, NoCapableAgent, ReviewLimitExceeded

router = APIRouter()


class CollaborationTaskSpec(BaseModel):
    """A task node from ``TaskSpec.to_dict``."""

    model_config = ConfigDict(extra="allow")

    task_id: str
    title: str
    requires: list[str] = []
    depends_on: list[str] = []
    budget_tokens: int = 0


class CollaborationTaskView(BaseModel):
    """A task node from ``SubTask.to_dict``."""

    model_config = ConfigDict(extra="allow")

    spec: CollaborationTaskSpec
    status: str
    assignee: str | None = None
    attempts: int = 0
    result: Any = None
    error: str | None = None


class CollaborationExecutionView(BaseModel):
    """One ``collaboration_task_executions`` row from ``_execution(row)``."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    run_id: str | None = None
    task_id: Any = None
    attempt: int = 0
    status: str | None = None
    child_run_id: str | None = None
    result: Any = None
    error: str | None = None
    reconcile_version: int = 0
    reconciled_by: str | None = None
    reconciled_at: Any = None
    reconcile_note: str | None = None
    last_checked_at: Any = None
    started_at: Any = None
    finished_at: Any = None
    created_at: Any = None


class CollaborationRunSummary(BaseModel):
    """One row from ``collaboration_store.list_runs``."""

    model_config = ConfigDict(extra="allow")

    id: str
    objective: str
    status: str
    revision: int = 0
    max_revisions: int = 0
    version: int = 0
    created_at: Any = None
    updated_at: Any = None
    workflow_id: Any = None
    workflow_status: Any = None
    workflow_started_at: Any = None
    workflow_closed_at: Any = None


class CollaborationRunListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    runs: list[CollaborationRunSummary]


class CollaborationRunView(BaseModel):
    """``collaboration_models.view(run, version, **extra)`` payload."""

    model_config = ConfigDict(extra="allow")

    run_id: str
    tenant_id: str
    objective: str
    status: str
    revision: int = 0
    max_revisions: int = 0
    tasks: dict[str, CollaborationTaskView] = {}
    messages: list[dict[str, Any]] = []
    shared: dict[str, str] = {}
    version: int = 0
    ready_tasks: list[str] = []
    terminal: bool = False
    executions: list[CollaborationExecutionView] | None = None
    executing: bool | None = None
    result: Any = None
    reconciliation: Any = None
    assignments: dict[str, str] | None = None


@router.post("/api/collaborations", status_code=201, response_model=CollaborationRunView, response_model_exclude_unset=True)
def create_collaboration(body: CollaborationCreate, auth=Depends(current_user), db=Depends(get_db)):
    try:
        graph = compile_graph(body)
    except GraphError as error:
        raise HTTPException(422, str(error)) from error

    run = new_run(body, graph, auth["tenant"])
    try:
        assignments = assign_agents(run, body)
    except NoCapableAgent as error:
        raise HTTPException(409, str(error)) from error

    collaboration_store.create_run(db, run, created_by=auth.get("sub"))
    audit(db, auth, "collaboration.create", "collaboration_run", run.run_id,
          {"objective": run.objective, "tasks": len(run.tasks)})
    db.commit()
    return view(run, 0, assignments=assignments)


@router.get("/api/collaborations", response_model=CollaborationRunListResponse, response_model_exclude_unset=True)
def list_collaborations(limit: int = Query(default=50, ge=1, le=200),
                        auth=Depends(current_user), db=Depends(get_db)):
    return {"runs": collaboration_store.list_runs(db, auth["tenant"], limit=limit)}


@router.get("/api/collaborations/{run_id}", response_model=CollaborationRunView, response_model_exclude_unset=True)
def get_collaboration(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    run, version = _load(db, auth, run_id)
    payload = view(run, version)
    payload["executions"] = collaboration_executions.list_for_run(db, auth["tenant"], run_id)
    return payload


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/start", response_model=CollaborationRunView, response_model_exclude_unset=True)
async def start_task(run_id: str, task_id: str, execute: bool = Query(default=False),
                     auth=Depends(current_user), db=Depends(get_db)):
    if execute:
        from services.team.engine import temporal_enabled

        if temporal_enabled():
            raise HTTPException(409, "automatic execution requires the database engine")
        return await run_in_threadpool(_start_and_enqueue, db, auth, run_id, task_id)

    def mutate(run: CollaborationRun) -> dict:
        task = run.start(task_id)
        return {"task_id": task.spec.task_id, "status": task.status}

    return await run_in_threadpool(
        partial(_mutate, details={"task_id": task_id}),
        db, auth, run_id, "collaboration.task.start", mutate,
    )


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/complete", response_model=CollaborationRunView, response_model_exclude_unset=True)
def complete_task(run_id: str, task_id: str, body: TaskResultBody,
                  auth=Depends(current_user), db=Depends(get_db)):
    def mutate(run: CollaborationRun) -> dict:
        task = run.complete(task_id, body.result)
        return {"task_id": task.spec.task_id, "status": task.status, "run_status": run.status.value}

    return _mutate(db, auth, run_id, "collaboration.task.complete", mutate,
                   details={"task_id": task_id})


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/fail", response_model=CollaborationRunView, response_model_exclude_unset=True)
def fail_task(run_id: str, task_id: str, body: TaskFailureBody,
              auth=Depends(current_user), db=Depends(get_db)):
    def mutate(run: CollaborationRun) -> dict:
        task = run.fail(task_id, body.error)
        return {"task_id": task.spec.task_id, "status": task.status, "run_status": run.status.value}

    return _mutate(db, auth, run_id, "collaboration.task.fail", mutate,
                   details={"task_id": task_id, "error": body.error})


@router.post("/api/collaborations/{run_id}/review", response_model=CollaborationRunView, response_model_exclude_unset=True)
def review_collaboration(run_id: str, body: ReviewBody,
                         auth=Depends(current_user), db=Depends(get_db)):
    """Reviewer 裁决。REVISE 会把未通过的任务打回 PENDING 并递增 revision。"""

    def mutate(run: CollaborationRun) -> dict:
        status = run.review(verdict=body.verdict, reviewer=auth.get("sub") or "",
                            feedback=body.feedback)
        return {"verdict": body.verdict, "status": status.value, "revision": run.revision}

    return _mutate(db, auth, run_id, "collaboration.review", mutate,
                   details={"verdict": body.verdict})


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/executions/{execution_id}/reconcile", response_model=CollaborationRunView, response_model_exclude_unset=True)
def reconcile_task_execution(run_id: str, task_id: str, execution_id: str, body: ReconcileBody,
                             auth=Depends(current_user), db=Depends(get_db)):
    """管理员读取 Agent 子运行后，安全地对账 UNCERTAIN 执行。"""
    require_admin(db, auth)
    outcome = reconcile_execution(
        db, tenant_id=auth["tenant"], actor=auth.get("sub"), run_id=run_id,
        task_id=task_id, execution_id=execution_id, action=body.action,
        note=body.note, expected_version=body.expected_version,
    )
    run, version = _load(db, auth, run_id)
    payload = view(run, version)
    payload["executions"] = collaboration_executions.list_for_run(db, auth["tenant"], run_id)
    payload["reconciliation"] = outcome
    return payload


def _load(db, auth, run_id: str) -> tuple[CollaborationRun, int]:
    try:
        return collaboration_store.load_run(db, auth["tenant"], run_id)
    except CollaborationNotFound as error:
        raise HTTPException(404, str(error)) from error
    except (ValueError, KeyError) as error:
        raise HTTPException(409, f"collaboration run is corrupted: {error}") from error


def _mutate(db, auth, run_id: str, action: str, mutate, *, details: dict | None = None):
    run, version = _load(db, auth, run_id)
    try:
        result = mutate(run)
    except ReviewLimitExceeded as error:
        raise HTTPException(409, str(error)) from error
    except NoCapableAgent as error:
        raise HTTPException(409, str(error)) from error
    except GraphError as error:
        raise HTTPException(422, str(error)) from error
    except KeyError as error:
        raise HTTPException(404, str(error).strip("'\"")) from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error

    try:
        new_version = collaboration_store.save_run(db, run, expected_version=version)
    except CollaborationConflict as error:
        raise HTTPException(409, str(error)) from error

    audit(db, auth, action, "collaboration_run", run.run_id, details or {})
    db.commit()
    payload = view(run, new_version, result=result)
    payload["executions"] = collaboration_executions.list_for_run(db, auth["tenant"], run_id)
    return payload


def _start_and_enqueue(db, auth, run_id: str, task_id: str) -> dict:
    """推进任务并入队；任务状态与执行记录在同一个提交里落库。"""
    run, version = _load(db, auth, run_id)
    try:
        task = run.start(task_id)
    except KeyError as error:
        raise HTTPException(404, str(error).strip("'\"")) from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error

    try:
        new_version = collaboration_store.save_run(db, run, expected_version=version)
    except CollaborationConflict as error:
        raise HTTPException(409, str(error)) from error

    collaboration_executions.enqueue(
        db, auth["tenant"], run_id, task.spec.task_id, task.attempts + 1,
        requested_by=auth.get("sub"),
    )
    audit(db, auth, "collaboration.task.start", "collaboration_run", run.run_id,
          {"task_id": task.spec.task_id})
    db.commit()

    payload = view(run, new_version, result={"task_id": task.spec.task_id, "status": task.status})
    payload["executions"] = collaboration_executions.list_for_run(db, auth["tenant"], run_id)
    payload["executing"] = True
    return payload

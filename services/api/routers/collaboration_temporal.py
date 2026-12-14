"""协作 API —— Temporal 引擎（docs/project.md §9.2）。

与数据库模式的路径、请求体、响应结构完全一致，区别只在于状态由工作流持有：

* 创建：构造并分配后启动工作流，立刻回查工作流状态作为响应；
* 推进：发信号 + 回查命令结果，业务拒绝仍是 400/404/409；
* 列表：读工作流通过 Activity 维护的 PostgreSQL 读模型。

HTTP 进程只在启动前登记 Workflow ID 与 ``STARTING`` 生命周期；聚合快照仍由
Temporal Activity 单写入。数据库队列模式继续使用自己的乐观并发写路径。
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from services.api import collaboration_store
from services.api.collaboration_store import list_runs
from services.api.database import get_db
from services.api.routers.collaboration_models import (
    CollaborationCreate,
    ReviewBody,
    TaskFailureBody,
    TaskResultBody,
    assign_agents,
    compile_graph,
    new_run,
    view,
)
from services.api.security import current_user
from services.team import GraphError, NoCapableAgent
from services.team import client as temporal
from services.team.workflow import workflow_id_for

router = APIRouter()

_ERROR_STATUS = {"not_found": 404, "conflict": 409, "invalid": 400}


@router.post("/api/collaborations", status_code=201)
async def create_collaboration(body: CollaborationCreate, auth=Depends(current_user),
                              db=Depends(get_db)):
    try:
        graph = compile_graph(body)
    except GraphError as error:
        raise HTTPException(422, str(error)) from error

    run = new_run(body, graph, auth["tenant"])
    try:
        assignments = assign_agents(run, body)
    except NoCapableAgent as error:
        raise HTTPException(409, str(error)) from error

    workflow_id = workflow_id_for(run.run_id)

    def register() -> None:
        try:
            collaboration_store.register_temporal_workflow(
                db, run, created_by=auth.get("sub"), workflow_id=workflow_id,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

    await run_in_threadpool(register)
    try:
        await temporal.start_collaboration(run.to_dict(), actor=auth.get("sub") or "")

        def mark_running() -> None:
            collaboration_store.set_temporal_lifecycle(
                db, auth["tenant"], run.run_id, workflow_id, "RUNNING",
            )
            db.commit()

        await run_in_threadpool(mark_running)
    except Exception as error:
        def mark_unknown(message: str) -> None:
            db.rollback()
            collaboration_store.set_temporal_lifecycle(
                db, auth["tenant"], run.run_id, workflow_id, "START_UNKNOWN", error=message,
            )
            db.commit()

        await run_in_threadpool(mark_unknown, str(error)[:2000])
        raise HTTPException(503, f"Temporal start outcome is unknown; inspect workflow {workflow_id}: {error}") from error
    snapshot = await _state(run.run_id)
    _require_tenant(snapshot, auth)
    metadata = await run_in_threadpool(
        collaboration_store.temporal_metadata, db, auth["tenant"], run.run_id,
    ) or {}
    return _view(snapshot, assignments=assignments, **metadata)


@router.get("/api/collaborations")
async def list_collaborations(limit: int = Query(default=50, ge=1, le=200),
                              auth=Depends(current_user), db=Depends(get_db)):
    runs = await run_in_threadpool(list_runs, db, auth["tenant"], limit=limit)
    return {"runs": runs}


@router.get("/api/collaborations/{run_id}")
async def get_collaboration(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    try:
        snapshot = await _state(run_id)
    except HTTPException as error:
        metadata = await run_in_threadpool(
            collaboration_store.temporal_metadata, db, auth["tenant"], run_id,
        )
        if error.status_code != 404 or not metadata or metadata.get("workflow_status") not in {
            "START_FAILED", "START_UNKNOWN",
        }:
            raise
        try:
            run, version = await run_in_threadpool(
                collaboration_store.load_run, db, auth["tenant"], run_id,
            )
        except collaboration_store.CollaborationNotFound:
            raise error
        payload = view(run, version)
        payload.update(metadata)
        return payload
    _require_tenant(snapshot, auth)
    metadata = await run_in_threadpool(
        collaboration_store.temporal_metadata, db, auth["tenant"], run_id,
    ) or {}
    return _view(snapshot, **metadata)


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/start")
async def start_task(run_id: str, task_id: str, auth=Depends(current_user)):
    return await _command(run_id, "start_task", task_id, actor=_actor(auth), tenant_id=auth["tenant"])


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/complete")
async def complete_task(run_id: str, task_id: str, body: TaskResultBody,
                        auth=Depends(current_user)):
    return await _command(run_id, "complete_task", task_id, body.result,
                          actor=_actor(auth), tenant_id=auth["tenant"])


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/fail")
async def fail_task(run_id: str, task_id: str, body: TaskFailureBody,
                    auth=Depends(current_user)):
    return await _command(run_id, "fail_task", task_id, body.error,
                          actor=_actor(auth), tenant_id=auth["tenant"])


@router.post("/api/collaborations/{run_id}/review")
async def review_collaboration(run_id: str, body: ReviewBody, auth=Depends(current_user)):
    return await _command(run_id, "review", body.verdict, _actor(auth), body.feedback,
                          actor=_actor(auth), tenant_id=auth["tenant"])


def _actor(auth: dict) -> str:
    """审计里的操作者；数据库模式用 ``auth["sub"]``，这里保持一致。"""
    return str(auth.get("sub") or "")


async def _state(run_id: str) -> dict:
    try:
        return await temporal.state(run_id)
    except temporal.CollaborationWorkflowMissing as error:
        raise HTTPException(404, str(error)) from error


async def _command(run_id: str, signal: str, *args, actor: str = "",
                   tenant_id: str) -> dict:
    command_id = uuid.uuid4().hex
    try:
        _require_tenant(await temporal.state(run_id), {"tenant": tenant_id})
        # 信号参数的尾部固定为 ``command_id``、``actor``：前者用于回查结果，
        # 后者由工作流写进审计，和数据库模式记录的 ``auth["sub"]`` 对齐。
        await temporal.send(run_id, signal, *args, command_id, actor)
    except temporal.CollaborationWorkflowMissing as error:
        raise HTTPException(404, str(error)) from error

    result = await temporal.await_command(run_id, command_id)
    snapshot = await _state(run_id)
    if result["ok"] is True:
        # ``result`` 由工作流按命令生成，形状与数据库模式的响应一致。
        return _view(snapshot, result=result.get("result"))

    status = _ERROR_STATUS.get(result["kind"])
    if status is None:
        # 工作流还没来得及处理：命令已入队，让客户端稍后查状态。
        return _view(snapshot, accepted=True, command_result=result)
    raise HTTPException(status, result["message"])


def _view(snapshot: dict, **extra) -> dict:
    payload = dict(snapshot["run"])
    payload["version"] = snapshot["version"]
    payload["ready_tasks"] = list(snapshot.get("ready_tasks") or [])
    payload["terminal"] = bool(snapshot.get("terminal"))
    payload.setdefault("workflow_id", workflow_id_for(str(payload["run_id"])))
    status = payload.get("status")
    payload.setdefault(
        "workflow_status",
        "COMPLETED" if status == "ACCEPTED" else status if status in {"FAILED", "CANCELLED"} else "RUNNING",
    )
    payload.update(extra)
    return payload


def _require_tenant(snapshot: dict, auth: dict) -> None:
    if str(snapshot.get("run", {}).get("tenant_id")) != str(auth.get("tenant")):
        # Hide whether another tenant's run id exists.
        raise HTTPException(404, "collaboration run not found")

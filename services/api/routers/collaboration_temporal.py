"""协作 API —— Temporal 引擎（docs/project.md §9.2）。

与数据库模式的路径、请求体、响应结构完全一致，区别只在于状态由工作流持有：

* 创建：构造并分配后启动工作流，立刻回查工作流状态作为响应；
* 推进：发信号 + 回查命令结果，业务拒绝仍是 400/404/409；
* 列表：读工作流通过 Activity 维护的 PostgreSQL 读模型。

HTTP 进程不写 ``collaboration_runs``，因此多副本之间不存在第二个写入者。
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from starlette.concurrency import run_in_threadpool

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

router = APIRouter()

_ERROR_STATUS = {"not_found": 404, "conflict": 409, "invalid": 400}


@router.post("/api/collaborations", status_code=201)
async def create_collaboration(body: CollaborationCreate, auth=Depends(current_user)):
    try:
        graph = compile_graph(body)
    except GraphError as error:
        raise HTTPException(422, str(error)) from error

    run = new_run(body, graph, auth["tenant"])
    try:
        assignments = assign_agents(run, body)
    except NoCapableAgent as error:
        raise HTTPException(409, str(error)) from error

    await temporal.start_collaboration(run.to_dict(), actor=auth.get("sub") or "")
    snapshot = await _state(run.run_id)
    return _view(snapshot, assignments=assignments)


@router.get("/api/collaborations")
async def list_collaborations(limit: int = Query(default=50, ge=1, le=200),
                              auth=Depends(current_user), db=Depends(get_db)):
    runs = await run_in_threadpool(list_runs, db, auth["tenant"], limit=limit)
    return {"runs": runs}


@router.get("/api/collaborations/{run_id}")
async def get_collaboration(run_id: str, auth=Depends(current_user)):
    return _view(await _state(run_id))


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/start")
async def start_task(run_id: str, task_id: str, auth=Depends(current_user)):
    return await _command(run_id, "start_task", task_id, actor=_actor(auth))


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/complete")
async def complete_task(run_id: str, task_id: str, body: TaskResultBody,
                        auth=Depends(current_user)):
    return await _command(run_id, "complete_task", task_id, body.result, actor=_actor(auth))


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/fail")
async def fail_task(run_id: str, task_id: str, body: TaskFailureBody,
                    auth=Depends(current_user)):
    return await _command(run_id, "fail_task", task_id, body.error, actor=_actor(auth))


@router.post("/api/collaborations/{run_id}/review")
async def review_collaboration(run_id: str, body: ReviewBody, auth=Depends(current_user)):
    return await _command(run_id, "review", body.verdict, _actor(auth), body.feedback,
                          actor=_actor(auth))


def _actor(auth: dict) -> str:
    """审计里的操作者；数据库模式用 ``auth["sub"]``，这里保持一致。"""
    return str(auth.get("sub") or "")


async def _state(run_id: str) -> dict:
    try:
        return await temporal.state(run_id)
    except temporal.CollaborationWorkflowMissing as error:
        raise HTTPException(404, str(error)) from error


async def _command(run_id: str, signal: str, *args, actor: str = "") -> dict:
    command_id = uuid.uuid4().hex
    try:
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
    payload.update(extra)
    return payload

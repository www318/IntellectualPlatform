"""IPX Team：多 Agent 协作运行（docs/project.md §7）。

HTTP 只负责「把一次目标拆成任务图、推进任务、收评审结论」，模型拆解与
Agent 执行都在服务层。任务状态由领域对象校验，路由不重复实现状态机。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api import collaboration_store
from services.api.collaboration_store import CollaborationConflict, CollaborationNotFound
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
from services.api.routers.common import audit
from services.api.security import current_user
from services.team import CollaborationRun, GraphError, NoCapableAgent, ReviewLimitExceeded

router = APIRouter()


@router.post("/api/collaborations", status_code=201)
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


@router.get("/api/collaborations")
def list_collaborations(limit: int = Query(default=50, ge=1, le=200),
                        auth=Depends(current_user), db=Depends(get_db)):
    return {"runs": collaboration_store.list_runs(db, auth["tenant"], limit=limit)}


@router.get("/api/collaborations/{run_id}")
def get_collaboration(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    run, version = _load(db, auth, run_id)
    return view(run, version)


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/start")
def start_task(run_id: str, task_id: str, auth=Depends(current_user), db=Depends(get_db)):
    def mutate(run: CollaborationRun) -> dict:
        task = run.start(task_id)
        return {"task_id": task.spec.task_id, "status": task.status}

    return _mutate(db, auth, run_id, "collaboration.task.start", mutate,
                   details={"task_id": task_id})


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/complete")
def complete_task(run_id: str, task_id: str, body: TaskResultBody,
                  auth=Depends(current_user), db=Depends(get_db)):
    def mutate(run: CollaborationRun) -> dict:
        task = run.complete(task_id, body.result)
        return {"task_id": task.spec.task_id, "status": task.status, "run_status": run.status.value}

    return _mutate(db, auth, run_id, "collaboration.task.complete", mutate,
                   details={"task_id": task_id})


@router.post("/api/collaborations/{run_id}/tasks/{task_id}/fail")
def fail_task(run_id: str, task_id: str, body: TaskFailureBody,
              auth=Depends(current_user), db=Depends(get_db)):
    def mutate(run: CollaborationRun) -> dict:
        task = run.fail(task_id, body.error)
        return {"task_id": task.spec.task_id, "status": task.status, "run_status": run.status.value}

    return _mutate(db, auth, run_id, "collaboration.task.fail", mutate,
                   details={"task_id": task_id, "error": body.error})


@router.post("/api/collaborations/{run_id}/review")
def review_collaboration(run_id: str, body: ReviewBody,
                         auth=Depends(current_user), db=Depends(get_db)):
    """Reviewer 裁决。REVISE 会把未通过的任务打回 PENDING 并递增 revision。"""

    def mutate(run: CollaborationRun) -> dict:
        status = run.review(verdict=body.verdict, reviewer=auth.get("sub") or "",
                            feedback=body.feedback)
        return {"verdict": body.verdict, "status": status.value, "revision": run.revision}

    return _mutate(db, auth, run_id, "collaboration.review", mutate,
                   details={"verdict": body.verdict})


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
    return view(run, new_version, result=result)

"""Generic Harness API facade.

The new door deliberately reuses the existing implementations instead of
copying them: runs are created through ``execute_agent_run`` and details,
events and cancellation are delegated to the execution run endpoints. Old and
new clients therefore read the same rows and the same event stream while the
migration is in progress.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query

from services.api.database import get_db
from services.api.routers.agent import cancel_agent_run, execute_agent_run
from services.api.routers.models import HarnessRunRequest, QueryRequest
from services.api.routers.runs import get_run as get_execution_run
from services.api.routers.runs import get_run_events as get_execution_run_events
from services.api.security import current_user
from services.harness_plugins import builtin_registry

router = APIRouter()


@router.get("/api/harness/plugins")
def list_harness_plugins(auth=Depends(current_user)):
    """The built-in plugins a tenant's Harness can assemble, with capabilities."""
    return {"plugins": [manifest.to_dict() for manifest in builtin_registry().manifests()]}


@router.post("/api/harness/runs", status_code=201)
async def create_harness_run(
    body: HarnessRunRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    query = QueryRequest(
        question=body.question,
        limit=body.limit,
        conversation_id=body.conversation_id,
        agent_id=body.agent_id,
        project_id=body.project_id,
        task_id=body.task_id,
        permission_mode=body.permission_mode,
        model_profile_id=body.model_profile_id,
    )
    policy = {"allowed_tools": body.allowed_tools, "max_risk_level": body.max_risk_level}
    return await execute_agent_run(
        body.knowledge_base_id, query, auth, db, tool_policy=policy,
    )


@router.get("/api/harness/runs/{run_id}")
def get_harness_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    return get_execution_run(run_id, auth=auth, db=db)


@router.get("/api/harness/runs/{run_id}/events")
async def get_harness_run_events(
    run_id: str,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    format: str = Query(default="sse", pattern="^(sse|json)$"),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    return await get_execution_run_events(
        run_id,
        after=after,
        limit=limit,
        format=format,
        last_event_id=last_event_id,
        auth=auth,
        db=db,
    )


@router.post("/api/harness/runs/{run_id}/cancel")
async def cancel_harness_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    return await cancel_agent_run(run_id, auth=auth, db=db)

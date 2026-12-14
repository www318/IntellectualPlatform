"""Durable workflow definition, version and run routes."""
from __future__ import annotations

import hashlib
import json
import os
import uuid

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from services.api.database import get_db
from services.api.routers.common import require_admin
from services.api.routers.models import WorkflowDefinitionRequest
from services.api.security import current_user
from services.workflow_engine.workflow_dag import compile_definition

router = APIRouter()


# --- response models -------------------------------------------------------
# See services/api/routers/runs.py for the convention: ``extra="allow"`` plus
# ``response_model_exclude_unset=True`` keeps the wire format unchanged while
# publishing a named schema. Timestamps stay ``Any``; JSON columns are parsed
# into objects by the handlers before returning.


class WorkflowSummary(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str | None = None
    active_version: int
    created_at: Any = None
    updated_at: Any = None
    run_count: int = 0


class WorkflowCreated(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    active_version: int


class WorkflowVersion(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    workflow_id: str
    version: int
    sha256: str


class WorkflowRunStarted(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    workflow_id: str
    version: int
    status: str


class WorkflowRunNode(BaseModel):
    model_config = ConfigDict(extra="allow")

    node_id: str
    node_type: str
    status: str
    input: Any = None
    output: Any = None
    error: str | None = None
    attempt_count: int = 0
    started_at: Any = None
    completed_at: Any = None


class WorkflowRun(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    workflow_id: str
    version_id: str
    version: int
    started_by: str | None = None
    temporal_workflow_id: str
    status: str
    input: Any = None
    result: Any = None
    error: str | None = None
    created_at: Any = None
    started_at: Any = None
    completed_at: Any = None
    project_id: str | None = None
    nodes: list[WorkflowRunNode] = []


class WorkflowRunListItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    version: int
    status: str
    started_by: str | None = None
    started_at: Any = None
    completed_at: Any = None
    error: str | None = None


@router.get("/api/v1/workflows", response_model=list[WorkflowSummary], response_model_exclude_unset=True)
@router.get("/v1/workflows", response_model=list[WorkflowSummary], response_model_exclude_unset=True)
def list_workflows(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    rows = db.execute(
        "SELECT d.id,d.name,d.description,d.active_version,d.created_at,d.updated_at,"
        "(SELECT COUNT(*) FROM workflow_runs r WHERE r.workflow_id=d.id AND r.tenant_id=d.tenant_id) AS run_count "
        "FROM workflow_definitions d WHERE d.tenant_id=? ORDER BY d.updated_at DESC,d.created_at DESC",
        (auth["tenant"],),
    ).fetchall()
    return [dict(row) for row in rows]


@router.post("/v1/workflows", status_code=201, response_model=WorkflowCreated, response_model_exclude_unset=True)
@router.post("/api/v1/workflows", status_code=201, response_model=WorkflowCreated, response_model_exclude_unset=True)
def create_workflow(body: WorkflowDefinitionRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        compile_definition(body.definition)
    except (ValueError, TypeError) as error:
        raise HTTPException(422, str(error)) from error
    workflow_id = str(uuid.uuid4())
    db.execute("INSERT INTO workflow_definitions(id,tenant_id,name,description,created_by) VALUES(?,?,?,?,?)", (workflow_id, auth["tenant"], body.name, body.description, auth["sub"]))
    db.commit()
    return {"id": workflow_id, "name": body.name, "active_version": 0}


@router.post("/v1/workflows/{workflow_id}/versions", status_code=201, response_model=WorkflowVersion, response_model_exclude_unset=True)
@router.post("/api/v1/workflows/{workflow_id}/versions", status_code=201, response_model=WorkflowVersion, response_model_exclude_unset=True)
def publish_workflow(workflow_id: str, body: dict, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    workflow = db.execute("SELECT * FROM workflow_definitions WHERE id=? AND tenant_id=?", (workflow_id, auth["tenant"])).fetchone()
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    try:
        compile_definition(body)
    except (ValueError, TypeError) as error:
        raise HTTPException(422, str(error)) from error
    version = workflow["active_version"] + 1
    definition_json = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(definition_json.encode()).hexdigest()
    version_id = str(uuid.uuid4())
    db.execute("INSERT INTO workflow_definition_versions(id,tenant_id,workflow_id,version,definition_json,definition_sha256,created_by) VALUES(?,?,?,?,?,?,?)", (version_id, auth["tenant"], workflow_id, version, definition_json, digest, auth["sub"]))
    db.execute("UPDATE workflow_definitions SET active_version=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (version, workflow_id))
    db.commit()
    return {"id": version_id, "workflow_id": workflow_id, "version": version, "sha256": digest}


@router.post("/v1/workflows/{workflow_id}/runs", status_code=202, response_model=WorkflowRunStarted, response_model_exclude_unset=True)
@router.post("/api/v1/workflows/{workflow_id}/runs", status_code=202, response_model=WorkflowRunStarted, response_model_exclude_unset=True)
async def start_workflow(workflow_id: str, body: dict | None = None, auth=Depends(current_user), db=Depends(get_db)):
    def prepare():
        """鉴权、读取已发布版本并登记 QUEUED 运行；整段同步 DB 只做一次线程切换。"""
        require_admin(db, auth)
        row = db.execute("SELECT v.* FROM workflow_definitions d JOIN workflow_definition_versions v ON v.workflow_id=d.id AND v.tenant_id=d.tenant_id AND v.version=d.active_version WHERE d.id=? AND d.tenant_id=?", (workflow_id, auth["tenant"])).fetchone()
        if not row:
            raise HTTPException(409, "Workflow has no published version")
        run_id = str(uuid.uuid4())
        temporal_id = f"ipx-dag-{run_id}"
        db.execute("INSERT INTO workflow_runs(id,tenant_id,workflow_id,version_id,version,started_by,temporal_workflow_id,status,input_json) VALUES(?,?,?,?,?,?,?,'QUEUED',?)", (run_id, auth["tenant"], workflow_id, row["id"], row["version"], auth["sub"], temporal_id, json.dumps(body or {}, ensure_ascii=False)))
        db.commit()
        return run_id, temporal_id, row

    run_id, temporal_id, row = await run_in_threadpool(prepare)
    try:
        from temporalio.client import Client
        from services.workflow_engine.dag_activities import DagWorkflow
        client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
        definition = json.loads(row["definition_json"])
        payload = {"run_id": run_id, "tenant_id": auth["tenant"], "user_id": auth["sub"],
                   "definition": definition, "input": body or {}}
        await client.start_workflow(DagWorkflow.run, payload, id=temporal_id, task_queue="ipx-dag-workflows")
    except Exception as error:
        def mark_failed(message: str) -> None:
            db.execute("UPDATE workflow_runs SET status='DISPATCH_FAILED',error=? WHERE id=?", (message, run_id))
            db.commit()

        await run_in_threadpool(mark_failed, str(error)[:1000])
        raise HTTPException(503, "Could not dispatch workflow") from error
    return {"run_id": run_id, "workflow_id": workflow_id, "version": row["version"], "status": "QUEUED"}


@router.get("/v1/workflows/runs/{run_id}", response_model=WorkflowRun, response_model_exclude_unset=True)
@router.get("/api/v1/workflows/runs/{run_id}", response_model=WorkflowRun, response_model_exclude_unset=True)
def get_workflow_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT * FROM workflow_runs WHERE id=? AND tenant_id=?", (run_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Workflow run not found")
    # PostgreSQL returns uuid.UUID; the token identity is text.
    if str(row["started_by"]) != str(auth["sub"]):
        require_admin(db, auth)
    nodes = db.execute("SELECT node_id,node_type,status,input_json,output_json,error,attempt_count,started_at,completed_at FROM workflow_node_runs WHERE workflow_run_id=? ORDER BY started_at,node_id", (run_id,)).fetchall()
    return {**dict(row), "input": json.loads(row["input_json"]), "result": json.loads(row["result_json"]), "nodes": [{**dict(node), "input": json.loads(node["input_json"]), "output": json.loads(node["output_json"])} for node in nodes]}


@router.get("/api/v1/workflows/{workflow_id}/runs", response_model=list[WorkflowRunListItem], response_model_exclude_unset=True)
def list_workflow_runs(workflow_id: str, limit: int = 20, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    if not 1 <= limit <= 100:
        raise HTTPException(422, "limit must be between 1 and 100")
    workflow = db.execute("SELECT 1 FROM workflow_definitions WHERE id=? AND tenant_id=?", (workflow_id, auth["tenant"])).fetchone()
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    rows = db.execute(
        "SELECT id,version,status,started_by,started_at,completed_at,error FROM workflow_runs "
        "WHERE workflow_id=? AND tenant_id=? ORDER BY started_at DESC LIMIT ?",
        (workflow_id, auth["tenant"], limit),
    ).fetchall()
    return [dict(row) for row in rows]

"""Agent 工作区：查看、写入、快照与回收。

HTTP 只做归属校验与视图组装；路径、配额与目录操作在
``services/workspace/store.py``，这样 Agent 的 ``workspace_*`` 工具与这里的
路由共用同一套边界检查。
"""
from __future__ import annotations

import base64
import binascii
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db
from services.api.routers.common import audit, is_admin
from services.api.routers.models import WorkspaceCreateRequest, WorkspaceWriteRequest
from services.api.security import current_user
from services.workspace import store

router = APIRouter()


# ---- response models -------------------------------------------------------


class WorkspaceModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    agent_id: str | None = None
    owner_user_id: str | None = None
    name: str
    status: str
    file_count: int
    byte_count: int
    quota_files: int
    quota_bytes: int
    run_id: str | None = None
    expires_at: Any = None
    last_activity_at: Any = None
    created_at: Any = None


class WorkspaceEntryModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str
    type: str
    bytes: int
    modified_at: str


class WorkspaceDetailModel(WorkspaceModel):
    """Workspace metadata plus the root (or requested) directory listing."""

    entries: list[WorkspaceEntryModel]
    files: int
    bytes: int


class WorkspaceListingModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str
    entries: list[WorkspaceEntryModel]
    files: int
    bytes: int
    quota_files: int
    quota_bytes: int


class WorkspaceWriteResultModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str
    bytes: int
    files: int
    workspace_bytes: int


class WorkspaceFileContentModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str
    encoding: str
    content: str
    truncated: bool
    bytes: int


class WorkspaceSnapshotModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    workspace_id: str
    snapshot: str
    bytes: int
    object_key: str | None = None


class WorkspaceRestoreModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    workspace_id: str
    restored: bool
    files: int
    bytes: int


class WorkspaceGcItemModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    workspace_id: str
    tenant_id: str
    expired_at: Any = None


class WorkspaceGcResultModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    deleted: int
    workspaces: list[WorkspaceGcItemModel]


def _errors(error: Exception) -> HTTPException:
    if isinstance(error, store.WorkspaceNotFound):
        return HTTPException(404, str(error))
    return HTTPException(400, str(error))


def _owned(db, tenant_id: str, workspace_id: str):
    row = db.execute(
        "SELECT * FROM agent_workspaces WHERE id=? AND tenant_id=?", (workspace_id, tenant_id)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Workspace not found")
    return row


def _require_access(db, auth, row) -> None:
    if is_admin(db, auth):
        return
    if str(row["owner_user_id"] or "") != str(auth["sub"]):
        raise HTTPException(403, "Workspace belongs to another user")


@router.get("/api/workspaces", response_model=list[WorkspaceModel], response_model_exclude_unset=True)
def list_workspaces(auth=Depends(current_user), db=Depends(get_db)):
    can_read_all = is_admin(db, auth)
    sql = "SELECT * FROM agent_workspaces WHERE tenant_id=? AND status='active'"
    parameters: tuple = (auth["tenant"],)
    if not can_read_all:
        sql += " AND owner_user_id=?"
        parameters += (auth["sub"],)
    rows = db.execute(sql + " ORDER BY last_activity_at DESC LIMIT 100", parameters).fetchall()
    return [store.view(row) for row in rows]


@router.post("/api/workspaces", status_code=201, response_model=WorkspaceModel, response_model_exclude_unset=True)
def create_workspace(body: WorkspaceCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    if body.agent_id:
        agent = db.execute(
            "SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?", (body.agent_id, auth["tenant"])
        ).fetchone()
        if agent is None:
            raise HTTPException(404, "Agent not found")
    try:
        row = store.ensure_workspace(db, auth["tenant"], auth["sub"], body.agent_id, name=body.name)
    except store.WorkspaceError as error:
        raise _errors(error) from error
    audit(db, auth, "workspace.create", "workspace", str(row["id"]), {"agent_id": body.agent_id})
    db.commit()
    return store.view(row)


@router.get("/api/workspaces/{workspace_id}", response_model=WorkspaceDetailModel, response_model_exclude_unset=True)
def workspace_detail(workspace_id: str, path: str = Query(default=""), auth=Depends(current_user), db=Depends(get_db)):
    row = _owned(db, auth["tenant"], workspace_id)
    _require_access(db, auth, row)
    try:
        listing = store.list_files(db, row, path)
    except store.WorkspaceError as error:
        raise _errors(error) from error
    return {**store.view(row), "entries": listing["entries"], "files": listing["files"], "bytes": listing["bytes"]}


@router.get("/api/workspaces/{workspace_id}/files", response_model=WorkspaceListingModel, response_model_exclude_unset=True)
def list_workspace_files(workspace_id: str, path: str = Query(default=""),
                         auth=Depends(current_user), db=Depends(get_db)):
    row = _owned(db, auth["tenant"], workspace_id)
    _require_access(db, auth, row)
    try:
        return store.list_files(db, row, path)
    except store.WorkspaceError as error:
        raise _errors(error) from error


@router.post("/api/workspaces/{workspace_id}/files", status_code=201, response_model=WorkspaceWriteResultModel, response_model_exclude_unset=True)
def write_workspace_file(workspace_id: str, body: WorkspaceWriteRequest,
                         auth=Depends(current_user), db=Depends(get_db)):
    row = _owned(db, auth["tenant"], workspace_id)
    _require_access(db, auth, row)
    if body.encoding == "base64":
        try:
            payload = base64.b64decode(body.content, validate=True)
        except (binascii.Error, ValueError) as error:
            raise HTTPException(400, "content is not valid base64") from error
    else:
        payload = body.content.encode("utf-8")
    try:
        result = store.write_file(db, row, body.path, payload, append=body.append)
    except store.WorkspaceError as error:
        raise _errors(error) from error
    audit(db, auth, "workspace.write", "workspace", workspace_id, {"path": result["path"], "bytes": result["bytes"]})
    db.commit()
    return result


@router.get("/api/workspaces/{workspace_id}/files/content", response_model=WorkspaceFileContentModel, response_model_exclude_unset=True)
def read_workspace_file(workspace_id: str, path: str = Query(min_length=1), max_bytes: int = Query(default=65536, ge=1),
                        auth=Depends(current_user), db=Depends(get_db)):
    row = _owned(db, auth["tenant"], workspace_id)
    _require_access(db, auth, row)
    try:
        return store.read_file(db, row, path, max_bytes=max_bytes)
    except store.WorkspaceError as error:
        raise _errors(error) from error


@router.post("/api/workspaces/{workspace_id}/snapshot", status_code=201, response_model=WorkspaceSnapshotModel, response_model_exclude_unset=True)
def snapshot_workspace(workspace_id: str, upload: bool = Query(default=False),
                       auth=Depends(current_user), db=Depends(get_db)):
    row = _owned(db, auth["tenant"], workspace_id)
    _require_access(db, auth, row)
    try:
        result = store.snapshot(db, row, upload=upload)
    except store.WorkspaceError as error:
        raise _errors(error) from error
    audit(db, auth, "workspace.snapshot", "workspace", workspace_id, {"object_key": result.get("object_key")})
    db.commit()
    return result


@router.post("/api/workspaces/{workspace_id}/restore", response_model=WorkspaceRestoreModel, response_model_exclude_unset=True)
def restore_workspace(workspace_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = _owned(db, auth["tenant"], workspace_id)
    _require_access(db, auth, row)
    try:
        result = store.restore(db, row)
    except store.WorkspaceError as error:
        raise _errors(error) from error
    audit(db, auth, "workspace.restore", "workspace", workspace_id, {"files": result["files"]})
    return result


@router.delete("/api/workspaces/{workspace_id}", status_code=204)
def delete_workspace(workspace_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = _owned(db, auth["tenant"], workspace_id)
    _require_access(db, auth, row)
    store.archive(db, row)
    audit(db, auth, "workspace.delete", "workspace", workspace_id)
    db.commit()


@router.post("/api/workspaces/gc", response_model=WorkspaceGcResultModel, response_model_exclude_unset=True)
def collect_expired_workspaces(limit: int = Query(default=200, ge=1, le=1000),
                               auth=Depends(current_user), db=Depends(get_db)):
    """运维入口：回收已过期的工作区目录。需要租户管理员权限。"""
    from services.api.routers.common import require_admin

    require_admin(db, auth)
    result = store.gc_expired(db, limit=limit)
    audit(db, auth, "workspace.gc", "workspace", "expired", {"deleted": result["deleted"]})
    db.commit()
    return result

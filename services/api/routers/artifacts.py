"""交付物：列表、详情、发布、新版本与预签名下载。

发布走 multipart，内容在服务端做类型校验后写入对象存储；下载只返回预签名
URL 并记录审计事件，API 进程不代理文件流。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from services.api.database import get_db
from services.api.routers.common import audit, is_admin
from services.api.security import current_user
from services.artifacts import magic
from services.artifacts import store

router = APIRouter()


def _fail(error: Exception) -> HTTPException:
    if isinstance(error, store.ArtifactNotFound):
        return HTTPException(404, str(error))
    if isinstance(error, store.ArtifactForbidden):
        return HTTPException(403, str(error))
    if isinstance(error, store.ArtifactStorageError):
        return HTTPException(503, str(error))
    if isinstance(error, magic.ArtifactRejected):
        return HTTPException(415, str(error))
    return HTTPException(400, str(error))


async def _payload(file: UploadFile) -> bytes:
    """读取上传内容，超过上限立即拒绝，避免把超大文件读进内存。"""
    limit = store.max_bytes()
    payload = await file.read(limit + 1)
    if len(payload) > limit:
        raise HTTPException(413, f"artifact exceeds the {limit} byte limit")
    return payload


# --- response models -------------------------------------------------------
# See services/api/routers/runs.py for the convention: ``extra="allow"`` plus
# ``response_model_exclude_unset=True`` keeps the wire format unchanged while
# publishing a named schema. Shapes come from services/artifacts/store.py
# (``view`` / ``detail`` / ``download``).


class ArtifactView(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    artifact_key: str
    name: str
    filename: str
    media_type: str
    size_bytes: int
    sha256: str
    version: int
    parent_id: str | None = None
    status: str
    workspace_id: str | None = None
    agent_id: str | None = None
    run_id: str | None = None
    created_by: str | None = None
    created_at: Any = None
    metadata: dict[str, Any] = {}


class ArtifactEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    event: str
    actor_user_id: str | None = None
    detail: dict[str, Any] = {}
    created_at: Any = None


class ArtifactVersionRef(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    version: int
    sha256: str
    created_at: Any = None


class ArtifactDetail(ArtifactView):
    events: list[ArtifactEvent] = []
    versions: list[ArtifactVersionRef] = []


class ArtifactDownload(BaseModel):
    model_config = ConfigDict(extra="allow")

    artifact_id: str
    version: int
    filename: str
    media_type: str
    sha256: str
    download_url: str
    expires_in: int


@router.get("/api/artifacts", response_model=list[ArtifactView], response_model_exclude_unset=True)
def list_artifacts(artifact_key: str = Query(default="", max_length=160),
                   run_id: str = Query(default="", max_length=64),
                   limit: int = Query(default=100, ge=1, le=500),
                   auth=Depends(current_user), db=Depends(get_db)):
    return store.list_artifacts(db, auth["tenant"], auth["sub"], can_read_all=is_admin(db, auth),
                                artifact_key=artifact_key, run_id=run_id, limit=limit)


@router.get("/api/artifacts/{artifact_id}", response_model=ArtifactDetail, response_model_exclude_unset=True)
def artifact_detail(artifact_id: str, auth=Depends(current_user), db=Depends(get_db)):
    try:
        return store.detail(db, auth["tenant"], auth["sub"], artifact_id, can_read_all=is_admin(db, auth))
    except store.ArtifactError as error:
        raise _fail(error) from error


@router.get("/api/artifacts/{artifact_id}/download", response_model=ArtifactDownload, response_model_exclude_unset=True)
def download_artifact(artifact_id: str, inline: bool = Query(default=False),
                      auth=Depends(current_user), db=Depends(get_db)):
    try:
        result = store.download(db, auth["tenant"], auth["sub"], artifact_id,
                                inline=inline, can_read_all=is_admin(db, auth))
    except store.ArtifactError as error:
        raise _fail(error) from error
    audit(db, auth, "artifact.download", "artifact", artifact_id, {"version": result["version"]})
    db.commit()
    return result


@router.post("/api/artifacts", status_code=201, response_model=ArtifactView, response_model_exclude_unset=True)
async def publish_artifact(file: UploadFile = File(...), name: str = Form(default=""),
                           artifact_key: str = Form(default=""), media_type: str = Form(default=""),
                           run_id: str = Form(default=""),
                           auth=Depends(current_user), db=Depends(get_db)):
    payload = await _payload(file)
    filename = file.filename or "artifact"
    declared = media_type or magic.media_type_for_filename(filename, file.content_type or "")

    def _publish() -> dict:
        """授权校验、落库与对象存储的同步段。"""
        if run_id:
            from services.api.routers import runs

            runs._authorized_run(db, auth, run_id)
        try:
            result = store.publish(db, auth["tenant"], auth["sub"], name=name, filename=filename,
                                   media_type=declared, payload=payload, artifact_key=artifact_key,
                                   run_id=run_id or None)
        except store.ArtifactError as error:
            raise _fail(error) from error
        except magic.ArtifactRejected as error:
            raise _fail(error) from error
        audit(db, auth, "artifact.publish", "artifact", result["id"],
              {"name": result["name"], "version": result["version"], "sha256": result["sha256"],
               "run_id": run_id or None})
        db.commit()
        return result

    return await run_in_threadpool(_publish)


@router.post("/api/artifacts/{artifact_id}/versions", status_code=201, response_model=ArtifactView, response_model_exclude_unset=True)
async def publish_artifact_version(artifact_id: str, file: UploadFile = File(...),
                                   name: str = Form(default=""), media_type: str = Form(default=""),
                                   run_id: str = Form(default=""),
                                   auth=Depends(current_user), db=Depends(get_db)):
    payload = await _payload(file)
    filename = file.filename or "artifact"
    declared = media_type or magic.media_type_for_filename(filename, file.content_type or "")

    def _add_version() -> dict:
        """授权校验、落库与对象存储的同步段。"""
        if run_id:
            from services.api.routers import runs

            runs._authorized_run(db, auth, run_id)
        try:
            result = store.add_version(db, auth["tenant"], auth["sub"], artifact_id, payload=payload,
                                       filename=filename, media_type=declared, name=name,
                                       can_read_all=is_admin(db, auth), run_id=run_id or None)
        except store.ArtifactError as error:
            raise _fail(error) from error
        except magic.ArtifactRejected as error:
            raise _fail(error) from error
        audit(db, auth, "artifact.version", "artifact", result["id"],
              {"version": result["version"], "run_id": run_id or None})
        db.commit()
        return result

    return await run_in_threadpool(_add_version)

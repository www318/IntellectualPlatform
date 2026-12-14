"""IPX Data Sources：连接器管理、同步触发与运行记录。"""
from __future__ import annotations

import asyncio
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from packages.connector_hub.models import ConnectorError
from services.api.database import get_db
from services.api.routers.common import audit, require_admin
from services.api.routers.models import DataSourceCreateRequest, DataSourceUpdateRequest
from services.api.security import current_user
from services.connector_hub import repository, service
from services.connector_hub.temporal import start_connector_sync

router = APIRouter()


# --- response models -------------------------------------------------------
# Shapes follow services/connector_hub/repository.py (``_source_row`` /
# ``_record_row``) and packages/connector_hub/models.py (``SyncReport.to_dict``).


class DataSourceView(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    kind: str
    config: dict[str, Any] = {}
    knowledge_base_id: str
    sync_mode: str
    schedule: str | None = None
    status: str
    last_sync_at: Any = None
    last_error: str | None = None
    resource_count: int
    checkpoint_cursor: str
    created_at: Any = None
    updated_at: Any = None


class SyncReportView(BaseModel):
    model_config = ConfigDict(extra="allow")

    data_source_id: str
    discovered: int
    added: int
    modified: int
    deleted: int
    skipped: int
    failed: int
    duration_ms: int
    errors: list[str] = []


class DataSourceSyncResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    status: str
    report: SyncReportView


class DataSourceSyncQueued(BaseModel):
    model_config = ConfigDict(extra="allow")

    workflow_id: str
    status: str


class SyncRunView(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    status: str
    discovered: int
    added: int
    modified: int
    deleted: int
    skipped: int
    failed: int
    duration_ms: int | None = None
    error: str | None = None
    started_at: Any = None
    finished_at: Any = None


class SyncedRecordView(BaseModel):
    model_config = ConfigDict(extra="allow")

    external_id: str
    document_id: str
    checksum: str
    size: int
    modified_at: Any = None
    acl: list[dict[str, Any]] = []
    deleted_at: Any = None
    updated_at: Any = None


def _public(row: dict) -> dict:
    state = row.get("state") or {}
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "config": row.get("config") or {},
        "knowledge_base_id": row["knowledge_base_id"],
        "sync_mode": row["sync_mode"],
        "schedule": row["schedule"],
        "status": row["status"],
        "last_sync_at": row["last_sync_at"],
        "last_error": row["last_error"],
        "resource_count": len(state.get("resources") or {}),
        "checkpoint_cursor": str(state.get("cursor") or ""),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@router.get("/api/data-sources", response_model=list[DataSourceView], response_model_exclude_unset=True)
def list_data_sources(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    return [_public(row) for row in repository.list_data_sources(db, auth["tenant"])]


@router.post("/api/data-sources", status_code=201, response_model=DataSourceView, response_model_exclude_unset=True)
def create_data_source(body: DataSourceCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        source = service.create_data_source(
            db, auth["tenant"], auth["sub"],
            name=body.name, kind=body.kind, config=body.config,
            knowledge_base_id=body.knowledge_base_id,
            sync_mode=body.sync_mode, schedule=body.schedule,
        )
    except service.DataSourceNotFound as error:
        raise HTTPException(404, str(error)) from error
    except (ConnectorError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    audit(db, auth, "data_source.create", "data_source", source["id"], {"kind": source["kind"]})
    db.commit()
    return _public(source)


@router.get("/api/data-sources/{data_source_id}", response_model=DataSourceView, response_model_exclude_unset=True)
def get_data_source(data_source_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    source = repository.get_data_source(db, auth["tenant"], data_source_id)
    if source is None:
        raise HTTPException(404, "Data source not found")
    return _public(source)


@router.patch("/api/data-sources/{data_source_id}", response_model=DataSourceView, response_model_exclude_unset=True)
def update_data_source(data_source_id: str, body: DataSourceUpdateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    fields = {key: value for key, value in body.model_dump().items() if value is not None}
    try:
        source = service.update_data_source(db, auth["tenant"], data_source_id, **fields)
    except service.DataSourceNotFound as error:
        raise HTTPException(404, str(error)) from error
    except (ConnectorError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    audit(db, auth, "data_source.update", "data_source", data_source_id, {"fields": sorted(fields)})
    db.commit()
    return _public(source)


@router.delete("/api/data-sources/{data_source_id}", status_code=204)
def delete_data_source(data_source_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        service.delete_data_source(db, auth["tenant"], data_source_id)
    except service.DataSourceNotFound as error:
        raise HTTPException(404, str(error)) from error
    audit(db, auth, "data_source.delete", "data_source", data_source_id)
    db.commit()


@router.post("/api/data-sources/{data_source_id}/sync", response_model=DataSourceSyncResult | DataSourceSyncQueued, response_model_exclude_unset=True)
def sync_data_source(data_source_id: str, mode: str | None = None, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    selected = (mode or os.getenv("IPX_CONNECTOR_SYNC_MODE", "inline")).strip().lower()
    if selected not in {"inline", "async"}:
        raise HTTPException(422, "mode must be inline or async")
    if selected == "async":
        if repository.get_data_source(db, auth["tenant"], data_source_id) is None:
            raise HTTPException(404, "Data source not found")
        try:
            workflow_id = asyncio.run(start_connector_sync(auth["tenant"], data_source_id))
        except Exception as error:
            raise HTTPException(503, f"Temporal is unavailable: {error}") from error
        audit(db, auth, "data_source.sync_async", "data_source", data_source_id, {"workflow_id": workflow_id})
        db.commit()
        return JSONResponse({"workflow_id": workflow_id, "status": "queued"}, status_code=202)
    try:
        outcome = service.run_sync(db, auth["tenant"], data_source_id)
    except service.DataSourceNotFound as error:
        raise HTTPException(404, str(error)) from error
    except service.SyncSkipped as error:
        raise HTTPException(409, str(error)) from error
    except (ConnectorError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    except Exception as error:
        raise HTTPException(502, f"Connector sync failed: {error}") from error
    audit(db, auth, "data_source.sync", "data_source", data_source_id, {
        "run_id": outcome.run_id, "status": outcome.status, "report": outcome.report.to_dict(),
    })
    db.commit()
    return {"run_id": outcome.run_id, "status": outcome.status, "report": outcome.report.to_dict()}


@router.post("/api/data-sources/{data_source_id}/sync-async", status_code=202, response_model=DataSourceSyncQueued, response_model_exclude_unset=True)
async def sync_data_source_async(data_source_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """把同步交给 Temporal；适合大目录或需要重试的同步。"""

    def _authorize() -> None:
        require_admin(db, auth)
        if repository.get_data_source(db, auth["tenant"], data_source_id) is None:
            raise HTTPException(404, "Data source not found")

    await run_in_threadpool(_authorize)
    try:
        workflow_id = await start_connector_sync(auth["tenant"], data_source_id)
    except Exception as error:
        raise HTTPException(503, f"Temporal is unavailable: {error}") from error

    def _record() -> dict:
        audit(db, auth, "data_source.sync_async", "data_source", data_source_id, {"workflow_id": workflow_id})
        db.commit()
        return {"workflow_id": workflow_id, "status": "queued"}

    return await run_in_threadpool(_record)


@router.get("/api/data-sources/{data_source_id}/runs", response_model=list[SyncRunView], response_model_exclude_unset=True)
def list_sync_runs(data_source_id: str, limit: int = 20, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    if repository.get_data_source(db, auth["tenant"], data_source_id) is None:
        raise HTTPException(404, "Data source not found")
    return repository.list_runs(db, auth["tenant"], data_source_id, min(max(limit, 1), 100))


@router.get("/api/data-sources/{data_source_id}/records", response_model=list[SyncedRecordView], response_model_exclude_unset=True)
def list_synced_records(
    data_source_id: str,
    limit: int = 100,
    include_deleted: bool = False,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    if repository.get_data_source(db, auth["tenant"], data_source_id) is None:
        raise HTTPException(404, "Data source not found")
    return repository.list_records(
        db, auth["tenant"], data_source_id, min(max(limit, 1), 500), include_deleted,
    )

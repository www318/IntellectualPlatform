"""租户级扩展注册表。

记录扩展 IPX 产品能力的插件（名称/类型/版本/启停/配置）。这是注册与治理层：
真正的执行沙箱、权限声明与 API 契约由 harness/skill/mcp 各自承担，本表只做
统一登记与启停，避免把"插件"做成一个笼统且越权的运行时。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from packages.plugin_runtime import (
    HookSpec,
    PluginManifest,
    PluginPermissionError,
    PluginValidationError,
)
from packages.plugin_spec import PluginSpecError
from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.routers.models import (
    PluginConfigRequest,
    PluginRequest,
    PluginUpdateRequest,
    PluginVersionRequest,
)
from services.api.security import current_user
from services.plugin_platform import config
from services.plugin_platform import gateway
from services.plugin_platform import jobs
from services.plugin_platform import registry as plugin_registry

router = APIRouter()


# --- response models -------------------------------------------------------
# Handlers that return plain dicts publish an empty 2xx schema by default. The
# models below mirror the keys the handlers and ``services.plugin_platform``
# return; ``extra="allow"`` + ``response_model_exclude_unset=True`` keeps the
# JSON wire format unchanged. The three 202 endpoints that build ``JSONResponse``
# directly (install / uninstall / runtime action) and the 204 delete stay
# unmodelled.


class PluginSummary(BaseModel):
    """``_plugin(row)``: a tenant plugin instance row."""

    model_config = ConfigDict(extra="allow")

    id: str
    key: str
    name: str
    kind: str
    version: str
    description: str
    enabled: bool
    state: str
    runtime_kind: str
    config: dict[str, Any]
    permissions: list[str]
    hooks: list[dict[str, Any]]
    created_at: Any = None
    updated_at: Any = None


class PluginVersion(BaseModel):
    """One ``plugin_versions`` row as built by ``registry._row``."""

    model_config = ConfigDict(extra="allow")

    id: str
    plugin_id: str
    version: str
    manifest: dict[str, Any]
    digest: str
    source: str
    artifact_ref: str
    signature: dict[str, Any] | None = None
    status: str
    created_at: Any = None


class PluginDetail(PluginSummary):
    """``registry.get_plugin``: instance row plus installed version (or null)."""

    current_version: PluginVersion | None = None


class PluginJob(BaseModel):
    """``_job_payload(job)``: one install / runtime job."""

    model_config = ConfigDict(extra="allow")

    id: str
    plugin_id: str
    version_id: str | None = None
    action: str
    status: str
    attempts: int
    max_attempts: int
    progress: dict[str, Any]
    error: str
    created_at: Any = None


class PluginRuntimeInstance(BaseModel):
    """One ``plugin_runtime_instances`` row in the runtime view."""

    model_config = ConfigDict(extra="allow")

    id: str
    mode: str
    state: str
    pid: int | None = None
    container_id: str | None = None
    restarts: int
    last_error: str
    started_at: Any = None
    last_health_at: Any = None
    stopped_at: Any = None


class PluginRuntimeView(BaseModel):
    """``GET /api/plugins/{id}/runtime``: latest instance or ``None``."""

    model_config = ConfigDict(extra="allow")

    instance: PluginRuntimeInstance | None = None


class PluginToolSyncResult(BaseModel):
    """``POST /api/plugins/{id}/tools/sync``: synced tool names + count."""

    model_config = ConfigDict(extra="allow")

    tools: list[str]
    count: int


class PluginUsageTool(BaseModel):
    """Per-tool call / error counters in the usage attribution payload."""

    model_config = ConfigDict(extra="allow")

    tool: str
    calls: int
    errors: int


class PluginUsageTrace(BaseModel):
    """One recent plugin span in the usage attribution payload."""

    model_config = ConfigDict(extra="allow")

    trace_id: str
    tool: str
    status: str
    created_at: Any = None


class PluginUsage(BaseModel):
    """``GET /api/plugins/{id}/usage``: calls / errors / latency / cost."""

    model_config = ConfigDict(extra="allow")

    plugin_id: str
    calls: int
    errors: int
    p50_ms: float
    p95_ms: float
    cost_usd: float
    by_tool: list[PluginUsageTool]
    recent_traces: list[PluginUsageTrace]


class PluginConfigView(BaseModel):
    """``GET`` / ``PUT /api/plugins/{id}/config`` with redacted secret refs."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    config_version: int | None = None
    values: dict[str, Any]
    schema_: dict[str, Any] = Field(alias="schema")
    missing_secrets: list[str]


class PluginConfigVersion(BaseModel):
    """One row from ``config.list_versions``."""

    model_config = ConfigDict(extra="allow")

    config_version: int
    values: dict[str, Any]
    created_by: str | None = None
    created_at: Any = None
    activated_at: Any = None


class PluginConfigActivated(BaseModel):
    """``POST .../config/versions/{n}/activate``: newly active version."""

    model_config = ConfigDict(extra="allow")

    config_version: int | None = None
    values: dict[str, Any]


def _json(value, fallback):
    if value in (None, ""):
        return fallback
    return json.loads(value) if isinstance(value, str) else value


def _plugin(row) -> dict:
    return {
        "id": row["id"],
        "key": row["key"],
        "name": row["name"],
        "kind": row["kind"],
        "version": row["version"],
        "description": row["description"],
        "enabled": bool(row["enabled"]),
        "state": row["state"] if "state" in row.keys() else "registered",
        "runtime_kind": row["runtime_kind"] if "runtime_kind" in row.keys() else "none",
        "config": _json(row["config"], {}),
        "permissions": _json(row.get("permissions_json"), []),
        "hooks": _json(row.get("hooks_json"), []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _validate_declaration(*, key: str, name: str, version: str, permissions,
                          hooks, description: str = "", config=None) -> PluginManifest:
    """在落库前用 manifest 校验层把关，非法声明直接 400，而不是存进去等运行时炸。"""
    config = config or {}
    return PluginManifest(
        key=key,
        name=name,
        version=version,
        permissions=tuple(str(permission) for permission in (permissions or ())),
        hooks=tuple(HookSpec.from_dict(hook) for hook in (hooks or ())),
        description=description,
        risk_level=int(config.get("risk_level", 0)) if isinstance(config, dict) else 0,
    )


@router.get("/api/plugins", response_model=list[PluginSummary], response_model_exclude_unset=True)
def list_plugins(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT * FROM plugins WHERE tenant_id=? ORDER BY kind, name",
        (auth["tenant"],),
    ).fetchall()
    return [_plugin(row) for row in rows]


@router.post(
    "/api/plugins", status_code=201,
    response_model=PluginSummary, response_model_exclude_unset=True,
)
def register_plugin(body: PluginRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    plugin_id = str(uuid.uuid4())
    key = (body.key or body.name).strip().lower().replace(" ", "-")
    try:
        _validate_declaration(
            key=key, name=body.name.strip(), version=body.version,
            permissions=body.permissions, hooks=body.hooks,
            description=body.description.strip(), config=body.config,
        )
    except (PluginValidationError, PluginPermissionError) as error:
        raise HTTPException(400, str(error)) from None
    try:
        db.execute(
            "INSERT INTO plugins(id,tenant_id,key,name,kind,version,description,config,permissions_json,hooks_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (plugin_id, auth["tenant"], key, body.name.strip(), body.kind,
             body.version, body.description.strip(), body.config, body.permissions, body.hooks),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A plugin with this key already exists") from None
        raise
    audit(db, auth, "plugin.register", "plugin", plugin_id,
          {"key": key, "kind": body.kind, "hooks": len(body.hooks)})
    db.commit()
    row = db.execute(
        "SELECT * FROM plugins WHERE id=? AND tenant_id=?",
        (plugin_id, auth["tenant"]),
    ).fetchone()
    return _plugin(row)


@router.patch(
    "/api/plugins/{plugin_id}",
    response_model=PluginSummary, response_model_exclude_unset=True,
)
def update_plugin(plugin_id: str, body: PluginUpdateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    current = db.execute(
        "SELECT key,name,version,description,config,permissions_json,hooks_json "
        "FROM plugins WHERE id=? AND tenant_id=?",
        (plugin_id, auth["tenant"]),
    ).fetchone()
    if not current:
        raise HTTPException(404, "Plugin not found")
    provided = body.model_dump(exclude_unset=True)

    # 涉及声明字段时，按「更新后的完整声明」重新校验，避免 PATCH 拼出非法组合。
    if "permissions" in provided or "hooks" in provided:
        permissions = provided.get("permissions", _json(current["permissions_json"], []))
        hooks = provided.get("hooks", _json(current["hooks_json"], []))
        try:
            _validate_declaration(
                key=current["key"],
                name=provided.get("name", current["name"]),
                version=provided.get("version", current["version"]),
                permissions=permissions,
                hooks=hooks,
                description=provided.get("description", current["description"]),
                config=provided.get("config", current["config"]),
            )
        except (PluginValidationError, PluginPermissionError) as error:
            raise HTTPException(400, str(error)) from None

    assignments = []
    values: list = []
    column_map = {"permissions": "permissions_json", "hooks": "hooks_json"}
    for field in ("name", "kind", "version", "description", "config", "enabled", "permissions", "hooks"):
        if field in provided:
            assignments.append(f"{column_map.get(field, field)}=?")
            values.append(provided[field])
    if assignments:
        values.extend([plugin_id, auth["tenant"]])
        db.execute(
            "UPDATE plugins SET " + ", ".join(assignments) + ", updated_at=now() "
            "WHERE id=? AND tenant_id=?",
            tuple(values),
        )
    audit(db, auth, "plugin.update", "plugin", plugin_id, {"fields": sorted(provided)})
    db.commit()
    row = db.execute(
        "SELECT * FROM plugins WHERE id=? AND tenant_id=?",
        (plugin_id, auth["tenant"]),
    ).fetchone()
    return _plugin(row)


@router.delete("/api/plugins/{plugin_id}", status_code=204)
def delete_plugin(plugin_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    result = db.execute(
        "DELETE FROM plugins WHERE id=? AND tenant_id=?",
        (plugin_id, auth["tenant"]),
    )
    if result.rowcount == 0:
        raise HTTPException(404, "Plugin not found")
    audit(db, auth, "plugin.delete", "plugin", plugin_id, {})
    db.commit()


# ---------------------------------------------------------------------------
# PLG-02：版本化注册表
# ---------------------------------------------------------------------------

@router.get(
    "/api/plugins/{plugin_id}",
    response_model=PluginDetail, response_model_exclude_unset=True,
)
def get_plugin(plugin_id: str, auth=Depends(current_user), db=Depends(get_db)):
    payload = plugin_registry.get_plugin(db, auth["tenant"], plugin_id)
    if not payload:
        raise HTTPException(404, "Plugin not found")
    return payload


@router.get(
    "/api/plugins/{plugin_id}/versions",
    response_model=list[PluginVersion], response_model_exclude_unset=True,
)
def list_plugin_versions(
    plugin_id: str, auth=Depends(current_user), db=Depends(get_db),
):
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    return plugin_registry.list_versions(db, auth["tenant"], plugin_id)


@router.post(
    "/api/plugins/{plugin_id}/versions", status_code=201,
    response_model=PluginVersion, response_model_exclude_unset=True,
)
def register_plugin_version(
    plugin_id: str, body: PluginVersionRequest,
    auth=Depends(current_user), db=Depends(get_db),
):
    """登记一个不可变版本：清单结构 + 语义校验、摘要计算、幂等冲突 409。"""
    require_admin(db, auth)
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    try:
        manifest = plugin_registry.parse_manifest(body.manifest)
    except PluginSpecError as error:
        raise HTTPException(400, "; ".join(error.errors)) from None
    if manifest.key != _plugin_key(db, auth["tenant"], plugin_id):
        raise HTTPException(
            400,
            f"manifest key {manifest.key!r} does not match the plugin key "
            f"{_plugin_key(db, auth['tenant'], plugin_id)!r}",
        )
    digest = (body.digest or manifest.digest()).lower()
    try:
        version = plugin_registry.register_version(
            db,
            tenant_id=auth["tenant"],
            plugin_id=plugin_id,
            manifest=manifest,
            digest=digest,
            source=body.source,
            artifact_ref=body.artifact_ref,
            created_by=auth["sub"],
            signature=body.signature,
        )
    except plugin_registry.RegistryError as error:
        raise HTTPException(400, str(error)) from None
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(
                409, "This plugin version is already registered"
            ) from None
        raise
    audit(db, auth, "plugin.version.register", "plugin", plugin_id,
          {"version": manifest.version, "digest": digest, "source": body.source})
    db.commit()
    return version


def _plugin_key(db, tenant_id: str, plugin_id: str) -> str:
    row = db.execute(
        "SELECT key FROM plugins WHERE id=? AND tenant_id=?",
        (plugin_id, tenant_id),
    ).fetchone()
    return row["key"] if row else ""


# ---------------------------------------------------------------------------
# PLG-03：安装任务（异步，202 + job 轮询）
# ---------------------------------------------------------------------------

@router.post("/api/plugins/{plugin_id}/install", status_code=202)
def install_plugin(
    plugin_id: str,
    auth=Depends(current_user), db=Depends(get_db),
    idempotency_key: str | None = None,
    source: str = "manual",
    version_id: str | None = None,
):
    """入队安装任务；重复提交同 Idempotency-Key 返回同一 job（幂等）。

    ``source`` 记录发起面（manual / marketplace），进审计；``version_id``
    可指定安装某个已登记版本（市场安装按目录引用入队）。
    """
    require_admin(db, auth)
    if source not in ("manual", "marketplace"):
        raise HTTPException(400, "source must be manual or marketplace")
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    if version_id:
        version = plugin_registry.get_version(db, auth["tenant"], version_id)
        if not version or str(version["plugin_id"]) != plugin_id:
            raise HTTPException(404, "Plugin version not found")
        if version["status"] not in ("validated", "installed"):
            raise HTTPException(400, "Plugin version is not installable")
    else:
        version = plugin_registry.current_version(db, auth["tenant"], plugin_id)
        if not version:
            # 允许「装最新登记版本」：取最近一条 validated/installed 版本。
            versions = plugin_registry.list_versions(db, auth["tenant"], plugin_id)
            versions = [v for v in versions if v["status"] in ("validated", "installed")]
            if not versions:
                raise HTTPException(400, "Register a plugin version before installing")
            version = versions[0]
    key = idempotency_key or f"install:{plugin_id}:{version['version']}"
    try:
        job, created = jobs.enqueue_job(
            db,
            tenant_id=auth["tenant"],
            plugin_id=plugin_id,
            version_id=version["id"],
            action="install",
            idempotency_key=key,
            requested_by=auth["sub"],
        )
    except jobs.JobError as error:
        raise HTTPException(400, str(error)) from None
    db.commit()
    audit(db, auth, "plugin.install.requested", "plugin", plugin_id,
          {"job_id": job.id, "version": version["version"], "created": created,
           "source": source})
    db.commit()
    return JSONResponse(
        status_code=202,
        content={"job_id": job.id, "status": job.status, "created": created},
    )


@router.post("/api/plugins/{plugin_id}/uninstall", status_code=202)
def uninstall_plugin(
    plugin_id: str, auth=Depends(current_user), db=Depends(get_db),
    idempotency_key: str | None = None,
):
    require_admin(db, auth)
    version = plugin_registry.current_version(db, auth["tenant"], plugin_id)
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    key = idempotency_key or f"uninstall:{plugin_id}"
    job, created = jobs.enqueue_job(
        db, tenant_id=auth["tenant"], plugin_id=plugin_id,
        version_id=version["id"] if version else None,
        action="uninstall", idempotency_key=key, requested_by=auth["sub"],
    )
    db.commit()
    audit(db, auth, "plugin.uninstall.requested", "plugin", plugin_id,
          {"job_id": job.id, "created": created})
    db.commit()
    return JSONResponse(
        status_code=202,
        content={"job_id": job.id, "status": job.status, "created": created},
    )


@router.get(
    "/api/plugins/jobs/{job_id}",
    response_model=PluginJob, response_model_exclude_unset=True,
)
def get_plugin_job(job_id: str, auth=Depends(current_user), db=Depends(get_db)):
    job = jobs.get_job(db, auth["tenant"], job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return _job_payload(job)


@router.post("/api/plugins/{plugin_id}/runtime/{action}", status_code=202)
def plugin_runtime_action(
    plugin_id: str, action: str,
    auth=Depends(current_user), db=Depends(get_db),
    idempotency_key: str | None = None,
):
    """start / stop / restart：入队 runtime job（202），由 worker 执行。"""
    require_admin(db, auth)
    if action not in {"start", "stop", "restart"}:
        raise HTTPException(400, "action must be start, stop or restart")
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    key = idempotency_key or f"{action}:{plugin_id}"
    job, created = jobs.enqueue_job(
        db, tenant_id=auth["tenant"], plugin_id=plugin_id,
        version_id=None, action=action, idempotency_key=key,
        requested_by=auth["sub"],
    )
    db.commit()
    audit(db, auth, f"plugin.runtime.{action}", "plugin", plugin_id,
          {"job_id": job.id, "created": created})
    db.commit()
    return JSONResponse(
        status_code=202,
        content={"job_id": job.id, "status": job.status, "created": created},
    )


@router.get(
    "/api/plugins/{plugin_id}/runtime",
    response_model=PluginRuntimeView, response_model_exclude_unset=True,
)
def get_plugin_runtime(
    plugin_id: str, auth=Depends(current_user), db=Depends(get_db),
):
    """运行时实例视图 + 最近健康（来自 plugin_runtime_instances）。"""
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    row = db.execute(
        "SELECT * FROM plugin_runtime_instances "
        "WHERE tenant_id=? AND plugin_id=? "
        "ORDER BY created_at DESC LIMIT 1",
        (auth["tenant"], plugin_id),
    ).fetchone()
    if not row:
        return {"instance": None}
    return {
        "instance": {
            "id": str(row["id"]),
            "mode": row["mode"],
            "state": row["state"],
            "pid": row["pid"],
            "container_id": row["container_ref"],
            "restarts": int(row["restarts"]),
            "last_error": row["last_error"] or "",
            "started_at": row["started_at"],
            "last_health_at": row["last_health_at"],
            "stopped_at": row["stopped_at"],
        }
    }


@router.get(
    "/api/plugins/{plugin_id}/jobs",
    response_model=list[PluginJob], response_model_exclude_unset=True,
)
def list_plugin_jobs(
    plugin_id: str, auth=Depends(current_user), db=Depends(get_db),
    limit: int = 20,
):
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    return [_job_payload(job) for job in jobs.list_jobs(
        db, auth["tenant"], plugin_id, limit=min(max(limit, 1), 100),
    )]


@router.post(
    "/api/plugins/{plugin_id}/tools/sync",
    response_model=PluginToolSyncResult, response_model_exclude_unset=True,
)
def sync_plugin_tools(
    plugin_id: str, auth=Depends(current_user), db=Depends(get_db),
):
    """把插件 capabilities 同步进 tool_definitions（source='plugin'）。"""
    require_admin(db, auth)
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    try:
        synced = gateway.sync_plugin_tools(
            db, tenant_id=auth["tenant"], plugin_id=plugin_id,
        )
    except gateway.GatewayError as error:
        raise HTTPException(404 if error.code == "not_found" else 400,
                            str(error)) from None
    audit(db, auth, "plugin.tools.sync", "plugin", plugin_id,
          {"tools": synced, "count": len(synced)})
    db.commit()
    return {"tools": synced, "count": len(synced)}


# ---------------------------------------------------------------------------
# PLG-12：用量归因（tool_executions.plugin_id + spans，不新建观测表）
# ---------------------------------------------------------------------------

@router.get(
    "/api/plugins/{plugin_id}/usage",
    response_model=PluginUsage, response_model_exclude_unset=True,
)
def plugin_usage(
    plugin_id: str, since: str | None = None,
    auth=Depends(current_user), db=Depends(get_db),
):
    """调用数 / 错误 / 延迟分位 / 分工具 / 成本 / 最近 trace。"""
    plugin = plugin_registry.get_plugin(db, auth["tenant"], plugin_id)
    if not plugin:
        raise HTTPException(404, "Plugin not found")
    if since:
        since_at = since
    else:
        since_at = (
            datetime.now(timezone.utc) - timedelta(days=30)
        ).isoformat()

    rows = db.execute(
        "SELECT tool_name, status, duration_ms, created_at "
        "FROM tool_executions "
        "WHERE tenant_id=? AND plugin_id=? AND created_at >= ? "
        "ORDER BY created_at DESC LIMIT 20000",
        (auth["tenant"], plugin_id, since_at),
    ).fetchall()

    durations = sorted(int(row["duration_ms"]) for row in rows)
    calls = len(rows)
    errors = sum(1 for row in rows if row["status"] == "failed")

    def _percentile(fraction: float) -> float:
        if not durations:
            return 0.0
        index = min(int(fraction * (len(durations) - 1)), len(durations) - 1)
        return round(float(durations[index]), 1)

    by_tool_map: dict[str, dict] = {}
    for row in rows:
        entry = by_tool_map.setdefault(
            row["tool_name"], {"tool": row["tool_name"], "calls": 0, "errors": 0},
        )
        entry["calls"] += 1
        if row["status"] == "failed":
            entry["errors"] += 1

    cost = db.execute(
        "SELECT COALESCE(SUM(ce.amount), 0) AS total "
        "FROM tool_executions te "
        "LEFT JOIN cost_entries ce "
        "  ON ce.execution_id = te.id AND ce.tenant_id = te.tenant_id "
        "WHERE te.tenant_id=? AND te.plugin_id=? AND te.created_at >= ?",
        (auth["tenant"], plugin_id, since_at),
    ).fetchone()

    prefix = f"plugin.{plugin['key']}."
    span_rows = db.execute(
        "SELECT trace_id, name, status, started_at FROM spans "
        "WHERE tenant_id=? AND name LIKE 'plugin.%' "
        "ORDER BY started_at DESC LIMIT 500",
        (auth["tenant"],),
    ).fetchall()
    recent_traces = [
        {
            "trace_id": row["trace_id"],
            "tool": row["name"][len(prefix):],
            "status": row["status"],
            "created_at": row["started_at"],
        }
        for row in span_rows
        if row["name"].startswith(prefix)
    ][:10]

    return {
        "plugin_id": plugin_id,
        "calls": calls,
        "errors": errors,
        "p50_ms": _percentile(0.50),
        "p95_ms": _percentile(0.95),
        "cost_usd": round(float(cost["total"] or 0), 6),
        "by_tool": sorted(by_tool_map.values(), key=lambda item: -item["calls"]),
        "recent_traces": recent_traces,
    }


def _job_payload(job) -> dict:
    return {
        "id": job.id,
        "plugin_id": job.plugin_id,
        "version_id": job.version_id,
        "action": job.action,
        "status": job.status,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "progress": job.progress,
        "error": job.error,
        "created_at": job.created_at,
    }


# ---------------------------------------------------------------------------
# PLG-04：配置引擎（Schema 校验 + secret 引用 + 版本）
# ---------------------------------------------------------------------------

def _config_schema_for(db, tenant_id: str, plugin_id: str) -> tuple[dict, str]:
    """取激活版本（或最新版本）清单里的 config_schema；无则空 schema。"""
    version = plugin_registry.current_version(db, tenant_id, plugin_id)
    if not version:
        versions = plugin_registry.list_versions(db, tenant_id, plugin_id)
        version = versions[0] if versions else None
    if not version:
        return {}, ""
    schema = (version["manifest"] or {}).get("config_schema") or {}
    return dict(schema), version["manifest"].get("key", "")


@router.get(
    "/api/plugins/{plugin_id}/config",
    response_model=PluginConfigView, response_model_exclude_unset=True,
)
def get_plugin_config(
    plugin_id: str, auth=Depends(current_user), db=Depends(get_db),
):
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    active = config.active_config(db, auth["tenant"], plugin_id)
    schema, _ = _config_schema_for(db, auth["tenant"], plugin_id)
    if not active:
        return {
            "config_version": None, "values": {}, "schema": schema,
            "missing_secrets": [],
        }
    config_version, values = active
    return {
        "config_version": config_version,
        "values": config.redact(values),
        "schema": schema,
        # 引用了但环境里取不到的 secret 名称（缺失要在读取时就报出来，
        # 而不是等运行时静默拿到空串）。
        "missing_secrets": config.missing_secrets(values),
    }


@router.put(
    "/api/plugins/{plugin_id}/config",
    response_model=PluginConfigView, response_model_exclude_unset=True,
)
def put_plugin_config(
    plugin_id: str, body: PluginConfigRequest,
    auth=Depends(current_user), db=Depends(get_db),
):
    """校验 → 新版本 → 激活；schema 错误 400 带逐条信息。"""
    require_admin(db, auth)
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    schema, _ = _config_schema_for(db, auth["tenant"], plugin_id)
    try:
        config_version = config.activate_config(
            db, tenant_id=auth["tenant"], plugin_id=plugin_id,
            values=body.values, schema=schema, created_by=auth["sub"],
        )
    except config.ConfigError as error:
        raise HTTPException(400, "; ".join(error.errors)) from None
    audit(db, auth, "plugin.config.update", "plugin", plugin_id,
          {"config_version": config_version})
    db.commit()
    active = config.active_config(db, auth["tenant"], plugin_id)
    values = active[1] if active else {}
    return {
        "config_version": config_version,
        "values": config.redact(values),
        "schema": schema,
        "missing_secrets": config.missing_secrets(values),
    }


@router.get(
    "/api/plugins/{plugin_id}/config/versions",
    response_model=list[PluginConfigVersion], response_model_exclude_unset=True,
)
def list_plugin_config_versions(
    plugin_id: str, auth=Depends(current_user), db=Depends(get_db),
):
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    return config.list_versions(db, auth["tenant"], plugin_id)


@router.post(
    "/api/plugins/{plugin_id}/config/versions/{config_version}/activate",
    response_model=PluginConfigActivated, response_model_exclude_unset=True,
)
def activate_plugin_config_version(
    plugin_id: str, config_version: int,
    auth=Depends(current_user), db=Depends(get_db),
):
    require_admin(db, auth)
    if not plugin_registry.get_plugin(db, auth["tenant"], plugin_id):
        raise HTTPException(404, "Plugin not found")
    try:
        config.activate_version(
            db, tenant_id=auth["tenant"], plugin_id=plugin_id,
            config_version=config_version,
        )
    except config.ConfigError as error:
        raise HTTPException(400, "; ".join(error.errors)) from None
    audit(db, auth, "plugin.config.activate", "plugin", plugin_id,
          {"config_version": config_version})
    db.commit()
    active = config.active_config(db, auth["tenant"], plugin_id)
    return {
        "config_version": active[0] if active else None,
        "values": config.redact(active[1]) if active else {},
    }

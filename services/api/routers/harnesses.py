"""Harness and model registry.

Harness is the execution framework (native loop, OpenHands, Codex...), not a
model provider. Providers/profiles describe *which model* is called; a harness
describes *how an agent runs*. Keeping them separate avoids the "one harness =
one model" mistake.

Credentials are references (environment or secret-manager names), never values.
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from services.agent_runtime.harness import HarnessCapabilities, HarnessUnavailable, adapter_for
from services.agent_runtime.external import DEFAULT_MAX_OUTPUT_BYTES
from services.agent_runtime.harness_capabilities import (
    CapabilityContractError,
    adapter_declared_flags,
    harness_capability_view,
    normalize_declared_capabilities,
)
from services.agent_runtime.isolation import ISOLATION_MODES
from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.routers.models import (
    SERVER_OWNED_CAPABILITY_FIELDS,
    HarnessRequest,
    HarnessUpdateRequest,
    ModelProfileRequest,
    ModelProviderRequest,
)
from services.api.security import current_user

router = APIRouter()

#: Capability names the registry accepts; matches ``HarnessCapabilities`` fields.
_VALID_CAPABILITIES = frozenset(HarnessCapabilities().as_dict().keys())


# --- response models -------------------------------------------------------
# See costs.py for the pattern: extra="allow" plus response_model_exclude_unset
# keeps the wire format compatible while publishing the shape.


class ModelProvider(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    kind: str
    base_url: str | None = None
    auth_ref: str | None = None
    status: str
    created_at: Any = None
    updated_at: Any = None


class ModelProfile(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    provider_id: str
    provider_name: str | None = None
    name: str
    model: str
    params: dict[str, Any] = {}
    context_window: int
    enabled: bool
    created_at: Any = None
    updated_at: Any = None


class Harness(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    kind: str
    version: str
    description: str | None = None
    default_model_profile_id: str | None = None
    default_model_profile_name: str | None = None
    enabled: bool
    config_schema: dict[str, Any] = {}
    config: dict[str, Any] = {}
    capabilities: list[str]
    # Capability layers are dicts keyed by capability name (see
    # harness_capability_view): declared / verified / effective each carry
    # their own detail, not a flat list.
    declared_capabilities: dict[str, Any]
    verified_capabilities: dict[str, Any]
    effective_capabilities: dict[str, Any]
    created_at: Any = None
    updated_at: Any = None


class HarnessHealth(BaseModel):
    model_config = ConfigDict(extra="allow")

    ok: bool
    message: str | None = None
    capabilities: dict[str, Any] | None = None
    declared_capabilities: dict[str, Any] = {}
    verified_capabilities: dict[str, Any] = {}
    effective_capabilities: dict[str, Any] = {}


def _provider(row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "base_url": row["base_url"],
        "auth_ref": row["auth_ref"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _json(value, fallback):
    if value in (None, ""):
        return fallback
    return json.loads(value) if isinstance(value, str) else value


def _profile(row) -> dict:
    params = _json(row["params_json"], {})
    return {
        "id": row["id"],
        "provider_id": row["provider_id"],
        "provider_name": row["provider_name"],
        "name": row["name"],
        "model": row["model"],
        "params": params,
        "context_window": int(row["context_window"]),
        "enabled": bool(row["enabled"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _capabilities(db, tenant_id: str, harness_id: str) -> list[str]:
    rows = db.execute(
        "SELECT capability FROM harness_capabilities WHERE tenant_id=? AND harness_id=? "
        "AND enabled ORDER BY capability",
        (tenant_id, harness_id),
    ).fetchall()
    return [row["capability"] for row in rows]


def _capability_view(kind: str, config: dict, legacy: list[str], *, enabled: bool) -> dict:
    """Declared / verified / effective view; verification is server-only."""
    adapter_flags: list[str] = []
    try:
        adapter_flags = adapter_declared_flags(adapter_for(kind, config))
    except HarnessUnavailable:
        adapter_flags = []
    return harness_capability_view(
        kind, config, legacy, adapters=adapter_flags, harness_enabled=enabled,
    )


def _harness(db, tenant_id: str, row) -> dict:
    config = _json(row["config_json"], {})
    kind = (row["kind"] or "native").strip().lower()
    capabilities = _capabilities(db, tenant_id, row["id"])
    view = _capability_view(kind, config, capabilities, enabled=bool(row["enabled"]))
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "version": row["version"],
        "description": row["description"],
        "default_model_profile_id": row["default_model_profile_id"],
        "default_model_profile_name": row["default_model_profile_name"],
        "enabled": bool(row["enabled"]),
        "config_schema": _json(row["config_schema_json"], {}),
        "config": config,
        # Kept for old clients; the three explicit layers are the new contract.
        "capabilities": capabilities,
        "declared_capabilities": view["declared"],
        "verified_capabilities": view["verified"],
        "effective_capabilities": view["effective"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _harness_query() -> str:
    return (
        "SELECT h.*, p.name AS default_model_profile_name FROM harnesses h "
        "LEFT JOIN model_profiles p ON p.id=h.default_model_profile_id AND p.tenant_id=h.tenant_id "
    )


def _ensure_profile(db, tenant_id: str, profile_id: str | None) -> None:
    if not profile_id:
        return
    row = db.execute(
        "SELECT id FROM model_profiles WHERE id=? AND tenant_id=?",
        (profile_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Model profile not found")


def _validate_harness_config(kind: str, config) -> dict:
    """Validate and normalize the runtime configuration of one Harness.

    The registry stores the configuration as JSONB; validating here means an
    invalid command or timeout cannot reach the executor and fail a Run later.
    Environment entries are *names*, never values: the executor copies them
    from its own environment, so a Harness definition can never smuggle a
    secret into the database.
    """
    kind = (kind or "native").strip().lower()
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise HTTPException(422, "config must be an object")
    server_owned = sorted(SERVER_OWNED_CAPABILITY_FIELDS.intersection(config))
    if server_owned:
        raise HTTPException(
            422, "不得提交服务端生成的能力验证字段: " + ", ".join(server_owned)
        )
    if kind == "native":
        if config:
            raise HTTPException(422, "native Harness 不接受运行配置")
        return {}

    command = config.get("command")
    if not isinstance(command, list) or not command:
        raise HTTPException(422, "外部 Harness 必须配置 command 列表")
    if len(command) > 64:
        raise HTTPException(422, "command 最多 64 项")
    cleaned_command: list[str] = []
    total_length = 0
    for item in command:
        if not isinstance(item, str) or not item or len(item) > 1024 or "\x00" in item:
            raise HTTPException(422, "command 每一项必须是 1-1024 字符的字符串")
        total_length += len(item)
        cleaned_command.append(item)
    if total_length > 8192:
        raise HTTPException(422, "command 总长度超过 8192 字符")

    protocol = str(
        config.get("protocol") or ("acp" if kind == "acp" else "ipx-jsonl")
    ).strip().lower()
    if kind == "acp":
        protocol = "acp"
    if protocol not in {"ipx-jsonl", "acp"}:
        raise HTTPException(422, "protocol 只支持 ipx-jsonl 或 acp")

    timeout = config.get("timeout_seconds", 600)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 3600:
        raise HTTPException(422, "timeout_seconds 必须是 1-3600 的整数")

    heartbeat_timeout = config.get("heartbeat_timeout_seconds", 60)
    if (
        isinstance(heartbeat_timeout, bool)
        or not isinstance(heartbeat_timeout, int)
        or not 1 <= heartbeat_timeout <= 3600
    ):
        raise HTTPException(422, "heartbeat_timeout_seconds 必须是 1-3600 的整数")

    env = config.get("env") or []
    if not isinstance(env, list) or len(env) > 32:
        raise HTTPException(422, "env 必须是最多 32 项的环境变量名列表")
    cleaned_env: list[str] = []
    for name in env:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise HTTPException(422, "env 只能包含环境变量名")
        if name not in cleaned_env:
            cleaned_env.append(name)

    # Isolation is selected by the server, never by client-supplied sandbox
    # arguments. The only per-Harness knob is whether isolation is mandatory.
    execution_isolation = str(config.get("execution_isolation") or "compat").strip().lower()
    if execution_isolation not in ISOLATION_MODES:
        raise HTTPException(422, "execution_isolation 只支持 compat 或 required")

    max_output_bytes = config.get("max_output_bytes", DEFAULT_MAX_OUTPUT_BYTES)
    if (
        isinstance(max_output_bytes, bool)
        or not isinstance(max_output_bytes, int)
        or not 1024 <= max_output_bytes <= 512 * 1024 * 1024
    ):
        raise HTTPException(422, "max_output_bytes 必须是 1024-536870912 的整数")

    try:
        declared = normalize_declared_capabilities(config.get("declared_capabilities"))
    except CapabilityContractError as error:
        raise HTTPException(422, str(error)) from None

    normalized = {
        "command": cleaned_command,
        "protocol": protocol,
        "timeout_seconds": timeout,
        "heartbeat_timeout_seconds": heartbeat_timeout,
        "max_output_bytes": max_output_bytes,
        "execution_isolation": execution_isolation,
        "env": cleaned_env,
    }
    if declared:
        normalized["declared_capabilities"] = declared
    return normalized


def _normalize_capabilities(kind: str, requested: list[str] | None, config: dict) -> list[str]:
    """Validate capability names; empty input falls back to the adapter defaults."""
    capabilities = list(requested or [])
    invalid = sorted({c for c in capabilities if c not in _VALID_CAPABILITIES})
    if invalid:
        raise HTTPException(422, f"无效的能力声明: {', '.join(invalid)}")
    if not capabilities:
        try:
            adapter = adapter_for(kind, config)
            capabilities = [name for name, enabled in adapter.capabilities.as_dict().items() if enabled]
        except HarnessUnavailable:
            capabilities = []
    return capabilities


@router.get("/api/model-providers", response_model=list[ModelProvider], response_model_exclude_unset=True)
def list_model_providers(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT * FROM model_providers WHERE tenant_id=? ORDER BY name",
        (auth["tenant"],),
    ).fetchall()
    return [_provider(row) for row in rows]


@router.post("/api/model-providers", status_code=201, response_model=ModelProvider, response_model_exclude_unset=True)
def create_model_provider(body: ModelProviderRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    provider_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO model_providers(id,tenant_id,name,kind,base_url,auth_ref,created_by) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                provider_id, auth["tenant"], body.name.strip(), body.kind,
                body.base_url, body.auth_ref, auth["sub"],
            ),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A provider with this name already exists") from None
        raise
    audit(db, auth, "model_provider.create", "model_provider", provider_id, {"name": body.name})
    db.commit()
    row = db.execute(
        "SELECT * FROM model_providers WHERE id=? AND tenant_id=?",
        (provider_id, auth["tenant"]),
    ).fetchone()
    return _provider(row)


@router.get("/api/model-profiles", response_model=list[ModelProfile], response_model_exclude_unset=True)
def list_model_profiles(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT p.*, v.name AS provider_name FROM model_profiles p "
        "JOIN model_providers v ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
        "WHERE p.tenant_id=? ORDER BY p.name",
        (auth["tenant"],),
    ).fetchall()
    return [_profile(row) for row in rows]


@router.post("/api/model-profiles", status_code=201, response_model=ModelProfile, response_model_exclude_unset=True)
def create_model_profile(body: ModelProfileRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    provider = db.execute(
        "SELECT id FROM model_providers WHERE id=? AND tenant_id=?",
        (body.provider_id, auth["tenant"]),
    ).fetchone()
    if not provider:
        raise HTTPException(404, "Model provider not found")
    profile_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO model_profiles"
            "(id,tenant_id,provider_id,name,model,params_json,context_window,enabled) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                profile_id, auth["tenant"], body.provider_id, body.name.strip(),
                body.model.strip(), body.params, body.context_window, body.enabled,
            ),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A model profile with this name already exists") from None
        raise
    audit(db, auth, "model_profile.create", "model_profile", profile_id, {"model": body.model})
    db.commit()
    row = db.execute(
        "SELECT p.*, v.name AS provider_name FROM model_profiles p "
        "JOIN model_providers v ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
        "WHERE p.id=? AND p.tenant_id=?",
        (profile_id, auth["tenant"]),
    ).fetchone()
    return _profile(row)


@router.get("/api/harnesses", response_model=list[Harness], response_model_exclude_unset=True)
def list_harnesses(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        _harness_query() + "WHERE h.tenant_id=? ORDER BY h.name, h.version",
        (auth["tenant"],),
    ).fetchall()
    return [_harness(db, auth["tenant"], row) for row in rows]


@router.post("/api/harnesses", status_code=201, response_model=Harness, response_model_exclude_unset=True)
def create_harness(body: HarnessRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    _ensure_profile(db, auth["tenant"], body.default_model_profile_id)
    config_input = dict(body.config)
    if body.declared_capabilities is not None:
        config_input["declared_capabilities"] = body.declared_capabilities
    config = _validate_harness_config(body.kind, config_input)
    capabilities = _normalize_capabilities(body.kind, body.capabilities, config)
    harness_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO harnesses"
            "(id,tenant_id,name,kind,version,description,default_model_profile_id,"
            "config_schema_json,config_json,created_by) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                harness_id, auth["tenant"], body.name.strip(), body.kind, body.version,
                body.description.strip(), body.default_model_profile_id,
                body.config_schema, config, auth["sub"],
            ),
        )
        for capability in capabilities:
            db.execute(
                "INSERT INTO harness_capabilities(tenant_id,harness_id,capability) VALUES(?,?,?) "
                "ON CONFLICT(harness_id,capability) DO UPDATE SET enabled=true",
                (auth["tenant"], harness_id, capability),
            )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A harness with this name and version already exists") from None
        raise
    audit(db, auth, "harness.create", "harness", harness_id, {"name": body.name, "kind": body.kind})
    db.commit()
    row = db.execute(
        _harness_query() + "WHERE h.id=? AND h.tenant_id=?",
        (harness_id, auth["tenant"]),
    ).fetchone()
    return _harness(db, auth["tenant"], row)


@router.patch("/api/harnesses/{harness_id}", response_model=Harness, response_model_exclude_unset=True)
def update_harness(
    harness_id: str,
    body: HarnessUpdateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    require_admin(db, auth)
    row = db.execute(
        "SELECT id, kind, config_json FROM harnesses WHERE id=? AND tenant_id=?",
        (harness_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Harness not found")

    provided = body.model_dump(exclude_unset=True)
    if "default_model_profile_id" in provided:
        _ensure_profile(db, auth["tenant"], provided["default_model_profile_id"])
    if "declared_capabilities" in provided:
        declared_value = provided.pop("declared_capabilities")
        base_config = provided.get("config")
        if base_config is None:
            base_config = _json(row["config_json"], {})
        if not isinstance(base_config, dict):
            raise HTTPException(422, "config must be an object")
        merged = dict(base_config)
        if declared_value is None:
            merged.pop("declared_capabilities", None)
        else:
            current = merged.get("declared_capabilities")
            combined = dict(current) if isinstance(current, dict) else {}
            combined.update(declared_value)
            merged["declared_capabilities"] = combined
        provided["config"] = merged
    if "config" in provided:
        if provided["config"] is None:
            provided.pop("config")
        else:
            provided["config"] = _validate_harness_config(row["kind"], provided["config"])
    assignments = []
    values: list[object] = []
    columns = {
        "config_schema": "config_schema_json",
        "config": "config_json",
    }
    for field in ("name", "description", "default_model_profile_id", "config_schema", "config", "enabled"):
        if field in provided:
            if field in columns and provided[field] is None:
                continue
            column = columns.get(field, field)
            assignments.append(f"{column}=?")
            values.append(provided[field])
    try:
        if assignments:
            values.extend([harness_id, auth["tenant"]])
            db.execute(
                "UPDATE harnesses SET " + ", ".join(assignments) + ", updated_at=now() "
                "WHERE id=? AND tenant_id=?",
                tuple(values),
            )
        if "capabilities" in provided:
            db.execute(
                "DELETE FROM harness_capabilities WHERE tenant_id=? AND harness_id=?",
                (auth["tenant"], harness_id),
            )
            for capability in provided["capabilities"] or []:
                db.execute(
                    "INSERT INTO harness_capabilities(tenant_id,harness_id,capability) VALUES(?,?,?)",
                    (auth["tenant"], harness_id, capability),
                )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A harness with this name/version already exists") from None
        raise
    audit(db, auth, "harness.update", "harness", harness_id, {"fields": sorted(provided)})
    db.commit()
    row = db.execute(
        _harness_query() + "WHERE h.id=? AND h.tenant_id=?",
        (harness_id, auth["tenant"]),
    ).fetchone()
    return _harness(db, auth["tenant"], row)


@router.get("/api/harnesses/{harness_id}/health", response_model=HarnessHealth, response_model_exclude_unset=True)
def harness_health(harness_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Probe a Harness's availability and declared capabilities without running it."""
    row = db.execute(
        "SELECT kind, config_json, enabled FROM harnesses WHERE id=? AND tenant_id=?",
        (harness_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Harness not found")
    config = _json(row["config_json"], {})
    kind = (row["kind"] or "native").strip().lower()
    legacy = _capabilities(db, auth["tenant"], harness_id)
    try:
        adapter = adapter_for(kind, config)
        response = adapter.health_check(config)
    except HarnessUnavailable as error:
        response = {
            "ok": False,
            "message": str(error),
            "capabilities": HarnessCapabilities().as_dict(),
        }
    view = _capability_view(kind, config, legacy, enabled=bool(row["enabled"]))
    response.update({
        "declared_capabilities": view["declared"],
        "verified_capabilities": view["verified"],
        "effective_capabilities": view["effective"],
    })
    return response

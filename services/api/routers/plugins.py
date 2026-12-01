"""租户级扩展注册表。

记录扩展 IPX 产品能力的插件（名称/类型/版本/启停/配置）。这是注册与治理层：
真正的执行沙箱、权限声明与 API 契约由 harness/skill/mcp 各自承担，本表只做
统一登记与启停，避免把"插件"做成一个笼统且越权的运行时。
"""
from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException

from packages.plugin_runtime import (
    HookSpec,
    PluginManifest,
    PluginPermissionError,
    PluginValidationError,
)
from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.routers.models import PluginRequest, PluginUpdateRequest
from services.api.security import current_user

router = APIRouter()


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


@router.get("/api/plugins")
def list_plugins(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT * FROM plugins WHERE tenant_id=? ORDER BY kind, name",
        (auth["tenant"],),
    ).fetchall()
    return [_plugin(row) for row in rows]


@router.post("/api/plugins", status_code=201)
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


@router.patch("/api/plugins/{plugin_id}")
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

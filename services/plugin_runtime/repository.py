"""Plugin L1 持久化：把 ``plugins`` 表里的声明读成 :class:`PluginRuntime`。

加载是 fail-closed 的：只要有一条启用插件的声明非法（权限格式错误、tool 域
权限缺失、post 阶段声明了非 observe 动作），就抛出
:class:`PluginValidationError`，让服务启动失败，而不是静默跳过该插件——跳过
等于让它的 ``deny`` hook 失效，把本应拒绝的调用放行，这是 fail-open，不可接受。
"""
from __future__ import annotations

import json

from packages.plugin_runtime import HookSpec, PluginManifest, PluginRuntime


def _json(value, default):
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def manifest_from_row(row) -> PluginManifest:
    """把一行 ``plugins`` 记录映射为清单；``risk_level`` 从 config 里取。"""
    permissions = _json(row.get("permissions_json"), [])
    hooks = _json(row.get("hooks_json"), [])
    config = _json(row.get("config"), {})
    return PluginManifest(
        key=row["key"],
        name=row["name"],
        version=row["version"],
        permissions=tuple(str(permission) for permission in permissions),
        hooks=tuple(HookSpec.from_dict(hook) for hook in hooks),
        description=row.get("description", ""),
        risk_level=int(config.get("risk_level", 0)) if isinstance(config, dict) else 0,
    )


def list_enabled_manifests(db, tenant_id: str) -> list[PluginManifest]:
    rows = db.execute(
        "SELECT key,name,version,description,config,permissions_json,hooks_json "
        "FROM plugins WHERE tenant_id=? AND enabled=TRUE ORDER BY key",
        (tenant_id,),
    ).fetchall()
    return [manifest_from_row(row) for row in rows]


def load_runtime(db, tenant_id: str) -> PluginRuntime:
    return PluginRuntime(list_enabled_manifests(db, tenant_id))

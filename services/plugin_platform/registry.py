"""插件版本注册表（PLG-02）。

``plugins`` 行是租户实例锚点（V052），本模块在其上叠加不可变的版本记录：
清单快照 + SHA-256 摘要 + 来源 + 签名状态。安装、生命周期、运行时都以
version 行为准；同一 key 的多个版本并存，`status` 区分
validated / installed / superseded / revoked。

所有函数接受已注入 ``app.tenant_id`` 的 db 连接（RLS 生效），不接受
tenant_id 之外的任何跨租户句柄。
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Mapping

from packages.plugin_spec import PluginPackageManifest, PluginSpecError

#: 版本状态（与 V124 注释一致）。
VERSION_STATUSES = frozenset({"validated", "installed", "superseded", "revoked"})

#: 版本来源。
SOURCES = frozenset({"upload", "marketplace", "builtin"})


class RegistryError(ValueError):
    """注册表操作非法。"""


def _load_json(value, fallback):
    """JSON 列可能以字符串到达（不同驱动），统一成 Python 值。"""
    if isinstance(value, str):
        try:
            return json.loads(value) if value else fallback
        except ValueError:
            return fallback
    return value if value is not None else fallback


def _row(row) -> dict[str, Any]:
    if row is None:
        return {}
    manifest = row["manifest_json"]
    if isinstance(manifest, str):
        manifest = json.loads(manifest)
    signature = row["signature_json"]
    if isinstance(signature, str) and signature:
        signature = json.loads(signature)
    return {
        "id": str(row["id"]),
        "plugin_id": str(row["plugin_id"]),
        "version": row["version"],
        "manifest": manifest,
        "digest": row["digest"],
        "source": row["source"],
        "artifact_ref": row["artifact_ref"],
        "signature": signature,
        "status": row["status"],
        "created_at": row["created_at"],
    }


def get_plugin(db, tenant_id: str, plugin_id: str) -> dict[str, Any] | None:
    """插件实例详情（含 state/runtime_kind 与当前安装版本）。"""
    row = db.execute(
        "SELECT * FROM plugins WHERE id=? AND tenant_id=?",
        (plugin_id, tenant_id),
    ).fetchone()
    if not row:
        return None
    payload = {
        "id": str(row["id"]),
        "key": row["key"],
        "name": row["name"],
        "kind": row["kind"],
        "version": row["version"],
        "description": row["description"],
        "enabled": bool(row["enabled"]),
        "state": row["state"] if "state" in row.keys() else "registered",
        "runtime_kind": row["runtime_kind"] if "runtime_kind" in row.keys() else "none",
        "config": _load_json(row["config"] if "config" in row.keys() else None, {}),
        "permissions": _load_json(
            row["permissions_json"] if "permissions_json" in row.keys() else None, [],
        ),
        "hooks": _load_json(row["hooks_json"] if "hooks_json" in row.keys() else None, []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    current = current_version(db, tenant_id, plugin_id)
    payload["current_version"] = current
    return payload


def register_version(
    db, *,
    tenant_id: str,
    plugin_id: str,
    manifest: PluginPackageManifest,
    digest: str,
    source: str = "upload",
    artifact_ref: str = "",
    created_by: str | None = None,
    signature: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """登记一个不可变版本；同 key 同版本重复登记按幂等处理（409 语义交由调用方）。"""
    if source not in SOURCES:
        raise RegistryError(f"unsupported source: {source}")
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest.lower()):
        raise RegistryError("digest must be a 64-character sha256 hex")
    version_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO plugin_versions"
        "(id,tenant_id,plugin_id,version,manifest_json,digest,source,artifact_ref,"
        " signature_json,status,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?,'validated',?)",
        (
            version_id, tenant_id, plugin_id, manifest.version,
            json.dumps(manifest.to_dict(), ensure_ascii=False),
            digest.lower(), source, artifact_ref,
            json.dumps(dict(signature), ensure_ascii=False) if signature else None,
            created_by,
        ),
    )
    # 与既有插件行的 version 列保持同步，列表页不用二次查询。
    db.execute(
        "UPDATE plugins SET version=?, updated_at=now() WHERE id=? AND tenant_id=?",
        (manifest.version, plugin_id, tenant_id),
    )
    return get_version(db, tenant_id, version_id)  # type: ignore[return-value]


def get_version(db, tenant_id: str, version_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM plugin_versions WHERE id=? AND tenant_id=?",
        (version_id, tenant_id),
    ).fetchone()
    return _row(row) if row else None


def get_version_by_number(
    db, tenant_id: str, plugin_id: str, version: str,
) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM plugin_versions "
        "WHERE tenant_id=? AND plugin_id=? AND version=?",
        (tenant_id, plugin_id, version),
    ).fetchone()
    return _row(row) if row else None


def list_versions(db, tenant_id: str, plugin_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM plugin_versions "
        "WHERE tenant_id=? AND plugin_id=? ORDER BY created_at DESC, version DESC",
        (tenant_id, plugin_id),
    ).fetchall()
    return [_row(row) for row in rows]


def current_version(db, tenant_id: str, plugin_id: str) -> dict[str, Any] | None:
    """当前安装版本：status='installed' 中最新的一条。"""
    row = db.execute(
        "SELECT * FROM plugin_versions "
        "WHERE tenant_id=? AND plugin_id=? AND status='installed' "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, plugin_id),
    ).fetchone()
    return _row(row) if row else None


def mark_status(
    db, *, tenant_id: str, plugin_id: str, version: str, status: str,
) -> None:
    """更新版本状态；installed 时把同插件其他 installed 版本降级为 superseded。"""
    if status not in VERSION_STATUSES:
        raise RegistryError(f"unsupported status: {status}")
    if status == "installed":
        db.execute(
            "UPDATE plugin_versions SET status='superseded' "
            "WHERE tenant_id=? AND plugin_id=? AND status='installed'",
            (tenant_id, plugin_id),
        )
    result = db.execute(
        "UPDATE plugin_versions SET status=? "
        "WHERE tenant_id=? AND plugin_id=? AND version=?",
        (status, tenant_id, plugin_id, version),
    )
    if result.rowcount == 0:
        raise RegistryError("version not found")


def parse_manifest(payload: Any) -> PluginPackageManifest:
    """把 API 传入的 dict 解析为已校验清单；聚合错误原样抛给路由层转 400。"""
    return PluginPackageManifest.from_dict(payload)


__all__ = [
    "RegistryError",
    "SOURCES",
    "VERSION_STATUSES",
    "current_version",
    "get_plugin",
    "get_version",
    "get_version_by_number",
    "list_versions",
    "mark_status",
    "parse_manifest",
    "register_version",
    "PluginSpecError",
]

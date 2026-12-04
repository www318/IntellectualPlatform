"""设备本地 MCP 目录的校验、发布与路由查询（文档 §6.5）。

设备通过已认证的通道上报 ``(revision, services[{local_service_id, tools[]}])``；
服务端只登记工具，不自动授权给 Agent。目录修订严格递增：乱序或重放的旧 revision
返回 409，避免把新目录覆盖成旧目录。

这里的工具名由服务端派生，客户端不能直接指定一个任意命令或冒用内置工具名。
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any

MAX_SERVICES = 20
MAX_TOOLS = 200
MAX_SCHEMA_BYTES = 64 * 1024
SERVICE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
REMOTE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
RISK_LEVELS = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}


class CatalogError(RuntimeError):
    """目录上报失败，带可映射到 HTTP 状态码的稳定原因。"""

    def __init__(self, message: str, *, status_code: int = 422, code: str = "INVALID_CATALOG"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def _digest(schema: dict) -> str:
    payload = json.dumps(schema, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _tool_name(device_id: str, service_id: str, remote_name: str) -> str:
    """设备目录工具名：带设备短前缀，保证多台设备不会互相覆盖。"""
    raw = f"device_{device_id[:8]}_{service_id}_{remote_name}".lower()
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", raw).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"device_{cleaned}"
    return cleaned[:120]


def normalize(payload: dict[str, Any]) -> dict[str, Any]:
    """校验并规范化上报内容；任何结构问题都在写库前拒绝。"""
    if not isinstance(payload, dict):
        raise CatalogError("catalog must be an object")
    try:
        revision = int(payload.get("revision"))
    except (TypeError, ValueError):
        raise CatalogError("revision must be a positive integer") from None
    if revision < 1:
        raise CatalogError("revision must be a positive integer")

    services = payload.get("services")
    if not isinstance(services, list):
        raise CatalogError("services must be a list")
    if len(services) > MAX_SERVICES:
        raise CatalogError(f"services exceed the limit of {MAX_SERVICES}")

    normalized: list[dict[str, Any]] = []
    seen_services: set[str] = set()
    seen_tools: set[tuple[str, str]] = set()
    for service in services:
        if not isinstance(service, dict):
            raise CatalogError("each service must be an object")
        service_id = str(service.get("local_service_id") or "").strip()
        if not SERVICE_ID.match(service_id):
            raise CatalogError(f"invalid local_service_id: {service_id or '(empty)'}")
        if service_id in seen_services:
            raise CatalogError(f"duplicate local_service_id: {service_id}")
        seen_services.add(service_id)
        tools = service.get("tools")
        if not isinstance(tools, list):
            raise CatalogError(f"tools of {service_id} must be a list")
        for tool in tools:
            if not isinstance(tool, dict):
                raise CatalogError("each tool must be an object")
            remote_name = str(tool.get("remote_name") or "").strip()
            if not REMOTE_NAME.match(remote_name):
                raise CatalogError(f"invalid remote_name in {service_id}: {remote_name or '(empty)'}")
            key = (service_id, remote_name)
            if key in seen_tools:
                raise CatalogError(f"duplicate tool: {service_id}/{remote_name}")
            seen_tools.add(key)
            schema = tool.get("input_schema") or {"type": "object"}
            if not isinstance(schema, dict):
                raise CatalogError(f"input_schema of {service_id}/{remote_name} must be an object")
            encoded = json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
            if len(encoded.encode("utf-8")) > MAX_SCHEMA_BYTES:
                raise CatalogError(f"input_schema of {service_id}/{remote_name} exceeds the size limit")
            risk = str(tool.get("risk_level") or "MEDIUM").upper()
            if risk not in RISK_LEVELS:
                raise CatalogError(f"invalid risk_level for {service_id}/{remote_name}: {risk}")
            description = str(tool.get("description") or "")[:1000]
            display_name = str(tool.get("name") or description or remote_name)[:200]
            normalized.append({
                "local_service_id": service_id,
                "remote_name": remote_name,
                "display_name": display_name,
                "description": description,
                "input_schema": schema,
                "schema_digest": _digest(schema),
                "risk_level": risk,
            })
    if len(normalized) > MAX_TOOLS:
        raise CatalogError(f"tools exceed the limit of {MAX_TOOLS}")
    return {"revision": revision, "tools": normalized}


def _unique_tool_name(db, tenant_id: str, device_id: str, desired: str,
                      existing_tool_id: str | None) -> str:
    """避免与其它设备或内置工具重名；冲突时追加设备短前缀。"""
    row = db.execute(
        "SELECT id FROM tool_definitions WHERE tenant_id=? AND name=? AND version='1.0.0'",
        (tenant_id, desired),
    ).fetchone()
    if row is None or (existing_tool_id and str(row["id"]) == existing_tool_id):
        return desired
    suffixed = f"{desired[:180]}_{device_id[:8]}"
    row = db.execute(
        "SELECT id FROM tool_definitions WHERE tenant_id=? AND name=? AND version='1.0.0'",
        (tenant_id, suffixed),
    ).fetchone()
    if row is None or (existing_tool_id and str(row["id"]) == existing_tool_id):
        return suffixed
    return f"{desired[:168]}_{device_id[:8]}_{uuid.uuid4().hex[:6]}"


def _ensure_parent(db, tenant_id: str, device_id: str):
    row = db.execute(
        "SELECT id,status FROM devices WHERE id=? AND tenant_id=? FOR UPDATE",
        (device_id, tenant_id),
    ).fetchone()
    if row is None:
        raise CatalogError("Device not found", status_code=404, code="DEVICE_NOT_FOUND")
    if str(row["status"]) != "active":
        raise CatalogError("Device is not active", status_code=403, code="DEVICE_INACTIVE")
    catalog = db.execute(
        "SELECT revision FROM device_tool_catalogs WHERE device_id=? AND tenant_id=? FOR UPDATE",
        (device_id, tenant_id),
    ).fetchone()
    return int(catalog["revision"] or 0) if catalog else 0


def _existing_routes(db, tenant_id: str, device_id: str) -> dict[tuple[str, str], dict]:
    rows = db.execute(
        "SELECT r.tool_id,r.local_service_id,r.remote_name,r.revision,r.schema_digest,"
        "r.active,t.name,t.enabled "
        "FROM device_tool_routes r JOIN tool_definitions t ON t.id=r.tool_id "
        "WHERE r.tenant_id=? AND r.device_id=?",
        (tenant_id, device_id),
    ).fetchall()
    return {
        (str(row["local_service_id"]), str(row["remote_name"])): {
            "tool_id": str(row["tool_id"]),
            "name": str(row["name"]),
            "active": bool(row["active"]),
            "schema_digest": str(row["schema_digest"]),
        }
        for row in rows
    }


def apply_catalog(db, tenant_id: str, device_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """在调用方事务内登记目录；返回新增/更新/移除摘要。"""
    catalog = normalize(payload)
    revision = catalog["revision"]
    current = _ensure_parent(db, tenant_id, device_id)
    if revision <= current:
        raise CatalogError(
            f"revision {revision} is not newer than the published revision {current}",
            status_code=409,
            code="STALE_REVISION",
        )

    existing = _existing_routes(db, tenant_id, device_id)
    seen: set[tuple[str, str]] = set()
    added: list[str] = []
    updated: list[str] = []
    unchanged: list[str] = []
    for tool in catalog["tools"]:
        key = (tool["local_service_id"], tool["remote_name"])
        seen.add(key)
        previous = existing.get(key)
        if previous is not None:
            tool_id = previous["tool_id"]
            name = previous["name"]
            db.execute(
                "UPDATE tool_definitions SET description=?,input_schema_json=?,risk_level=?,"
                "remote_name=?,enabled=TRUE,transport='device' WHERE id=? AND tenant_id=?",
                (
                    tool["description"], tool["input_schema"], tool["risk_level"],
                    tool["remote_name"], tool_id, tenant_id,
                ),
            )
            db.execute(
                "UPDATE device_tool_routes SET revision=?,schema_digest=?,input_schema_json=?,"
                "display_name=?,risk_level=?,active=TRUE,updated_at=now() WHERE tool_id=?",
                (
                    revision, tool["schema_digest"], tool["input_schema"],
                    tool["display_name"], tool["risk_level"], tool_id,
                ),
            )
            if previous["active"] and previous["schema_digest"] == tool["schema_digest"]:
                unchanged.append(name)
            else:
                updated.append(name)
            db.execute(
                "INSERT INTO device_capabilities(tenant_id,device_id,tool_name,granted) "
                "VALUES(?,?,?,TRUE) ON CONFLICT (device_id,tool_name) DO UPDATE SET granted=TRUE",
                (tenant_id, device_id, name),
            )
            continue

        name = _unique_tool_name(
            db, tenant_id, device_id,
            _tool_name(device_id, tool["local_service_id"], tool["remote_name"]), None,
        )
        row = db.execute(
            "SELECT id FROM tool_definitions WHERE tenant_id=? AND name=? AND version='1.0.0'",
            (tenant_id, name),
        ).fetchone()
        if row is not None:
            # 老版本留下的定义没有路由：复用 ID，避免同版本唯一键冲突。
            tool_id = str(row["id"])
            db.execute(
                "UPDATE tool_definitions SET description=?,input_schema_json=?,risk_level=?,"
                "remote_name=?,enabled=TRUE,transport='device' WHERE id=? AND tenant_id=?",
                (
                    tool["description"], tool["input_schema"], tool["risk_level"],
                    tool["remote_name"], tool_id, tenant_id,
                ),
            )
        else:
            tool_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO tool_definitions(id,tenant_id,name,version,description,"
                "input_schema_json,transport,remote_name,risk_level,enabled) "
                "VALUES(?,?,?,'1.0.0',?,?,'device',?,?,TRUE)",
                (
                    tool_id, tenant_id, name, tool["description"], tool["input_schema"],
                    tool["remote_name"], tool["risk_level"],
                ),
            )
        db.execute(
            "INSERT INTO device_tool_routes(tool_id,tenant_id,device_id,local_service_id,"
            "remote_name,display_name,revision,schema_digest,input_schema_json,risk_level,active) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,TRUE)",
            (
                tool_id, tenant_id, device_id, tool["local_service_id"], tool["remote_name"],
                tool["display_name"], revision, tool["schema_digest"], tool["input_schema"],
                tool["risk_level"],
            ),
        )
        added.append(name)
        db.execute(
            "INSERT INTO device_capabilities(tenant_id,device_id,tool_name,granted) "
            "VALUES(?,?,?,TRUE) ON CONFLICT (device_id,tool_name) DO UPDATE SET granted=TRUE",
            (tenant_id, device_id, name),
        )

    removed: list[str] = []
    for key, previous in existing.items():
        if key in seen or not previous["active"]:
            continue
        db.execute(
            "UPDATE device_tool_routes SET active=FALSE,revision=?,updated_at=now() WHERE tool_id=?",
            (revision, previous["tool_id"]),
        )
        db.execute(
            "UPDATE tool_definitions SET enabled=FALSE WHERE id=? AND tenant_id=?",
            (previous["tool_id"], tenant_id),
        )
        db.execute(
            "UPDATE device_capabilities SET granted=FALSE WHERE tenant_id=? AND device_id=? AND tool_name=?",
            (tenant_id, device_id, previous["name"]),
        )
        removed.append(previous["name"])

    db.execute(
        "INSERT INTO device_tool_catalogs(device_id,tenant_id,revision,published_at,updated_at) "
        "VALUES(?,?,?,now(),now()) "
        "ON CONFLICT (device_id) DO UPDATE SET revision=EXCLUDED.revision,"
        "published_at=now(),updated_at=now()",
        (device_id, tenant_id, revision),
    )
    return {
        "revision": revision,
        "added": added,
        "updated": updated,
        "unchanged": unchanged,
        "removed": removed,
        "tool_count": len(catalog["tools"]),
    }


def publish(tenant_id: str, device_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """网关/HTTP 共用入口：独立连接、提交或回滚。"""
    from services.api.database import connect

    db = connect(tenant_id)
    try:
        result = apply_catalog(db, tenant_id, device_id, payload)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def catalog_snapshot(db, tenant_id: str, device_id: str) -> dict[str, Any]:
    catalog = db.execute(
        "SELECT revision,published_at,updated_at FROM device_tool_catalogs "
        "WHERE tenant_id=? AND device_id=?",
        (tenant_id, device_id),
    ).fetchone()
    rows = db.execute(
        "SELECT r.tool_id,r.local_service_id,r.remote_name,r.display_name,r.revision,"
        "r.schema_digest,r.input_schema_json,r.risk_level,t.name,t.enabled "
        "FROM device_tool_routes r JOIN tool_definitions t ON t.id=r.tool_id "
        "WHERE r.tenant_id=? AND r.device_id=? AND r.active=TRUE ORDER BY r.local_service_id,r.remote_name",
        (tenant_id, device_id),
    ).fetchall()
    return {
        "revision": int(catalog["revision"] or 0) if catalog else 0,
        "published_at": catalog["published_at"].isoformat() if catalog and catalog["published_at"] else None,
        "tools": [
            {
                "tool_id": str(row["tool_id"]),
                "name": str(row["name"]),
                "local_service_id": str(row["local_service_id"]),
                "remote_name": str(row["remote_name"]),
                "display_name": str(row["display_name"]),
                "revision": int(row["revision"]),
                "schema_digest": str(row["schema_digest"]),
                "input_schema": row["input_schema_json"],
                "risk_level": str(row["risk_level"]),
                "enabled": bool(row["enabled"]),
            }
            for row in rows
        ],
    }


def route_for_tool(db, tenant_id: str, tool_id: str) -> dict[str, Any] | None:
    """执行设备工具时读取路由；没有登记过的本地工具返回 None。"""
    row = db.execute(
        "SELECT r.local_service_id,r.remote_name,r.revision,r.schema_digest,r.device_id,t.name "
        "FROM device_tool_routes r JOIN tool_definitions t ON t.id=r.tool_id "
        "WHERE r.tenant_id=? AND r.tool_id=? AND r.active=TRUE",
        (tenant_id, tool_id),
    ).fetchone()
    if row is None:
        return None
    return {
        "device_id": str(row["device_id"]),
        "tool_name": str(row["name"]),
        "local_service_id": str(row["local_service_id"]),
        "remote_name": str(row["remote_name"]),
        "revision": int(row["revision"]),
        "schema_digest": str(row["schema_digest"]),
    }

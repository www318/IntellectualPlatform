"""设备注册与授权：用户在自家电脑上装好运行时后，能自助完成配对。

令牌不落库——它由 ``HMAC(IPX_INTERNAL_HMAC_SECRET, "ipx-device:{tenant}:{device}")``
确定性派生（见 ``services/device_gateway/protocol.py``），所以"重新配对"只是把同一个
令牌再给一次；真正吊销靠 ``devices.status='revoked'``，并顺手让网关断开在线连接。

权限是租户级的：只有管理员能注册、改、吊销设备，因为这三件事都会扩大"服务端可以在
谁家的机器上执行什么"的范围。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Iterator

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict

from services.agent_runtime import device_catalog
from services.agent_runtime.device_tools import disconnect_device, online_device_ids
from services.api.database import connect, get_db
from services.api.routers.common import audit, require_admin
from services.api.routers.models import (
    DeviceCapabilitiesRequest,
    DeviceCatalogRequest,
    DeviceCreateRequest,
    DeviceUpdateRequest,
)
from services.api.security import current_user
from services.device_gateway import protocol

router = APIRouter()

#: active 才能连网关；pending 是注册后的待批准态；revoked 立即失效。
DEVICE_STATUSES = {"active", "pending", "revoked"}

#: 与 ``device_requests.status`` 的 CHECK 约束一致，用于查询过滤与报错文案。
REQUEST_STATUSES = {"pending", "ok", "failed", "timeout", "offline"}


# --- response models -------------------------------------------------------
# See services/api/routers/runs.py for the convention: ``extra="allow"`` plus
# ``response_model_exclude_unset=True`` keeps the wire format unchanged while
# publishing a named schema. JSONB columns come back as JSON text through the
# connection layer, so schema-like fields stay ``Any``.


class DeviceView(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    platform: str
    status: str
    workspace: str | None = None
    capabilities: list[str] = []
    online: bool | None = None
    last_seen_at: Any = None
    created_at: Any = None


class DeviceRegistered(DeviceView):
    token: str


class DeviceUpdated(DeviceView):
    disconnected: bool | None = None


class DeviceListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    devices: list[DeviceView]
    gateway: str


class DeviceStatusResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    status: str
    disconnected: bool | None = None


class DevicePurged(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    deleted: bool
    disconnected: bool


class DeviceToken(BaseModel):
    model_config = ConfigDict(extra="allow")

    device_id: str
    token: str


class DeviceCapabilities(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    capabilities: list[str]
    disconnected: bool
    reconnect_required: bool


class DeviceToolCatalogItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    tool_id: str
    name: str
    local_service_id: str
    remote_name: str
    display_name: str
    revision: int
    schema_digest: str
    input_schema: Any = None
    risk_level: str
    enabled: bool


class DeviceToolCatalog(BaseModel):
    model_config = ConfigDict(extra="allow")

    revision: int
    published_at: Any = None
    tools: list[DeviceToolCatalogItem]
    device_id: str
    device_name: str


class DeviceToolCatalogPublish(BaseModel):
    model_config = ConfigDict(extra="allow")

    revision: int
    added: list[str]
    updated: list[str]
    unchanged: list[str]
    removed: list[str]
    tool_count: int


class DeviceRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tool_name: str
    status: str
    arguments: dict[str, Any]
    result_bytes: int | None = None
    error: str | None = None
    run_id: str | None = None
    created_at: Any = None
    completed_at: Any = None
    duration_ms: int | None = None


class DeviceRequestList(BaseModel):
    model_config = ConfigDict(extra="allow")

    device_id: str
    requests: list[DeviceRequest]


def _device(db, tenant_id: str, device_id: str):
    row = db.execute(
        "SELECT id,name,platform,status,workspace,last_seen_at,created_by,created_at "
        "FROM devices WHERE id=? AND tenant_id=?",
        (device_id, tenant_id),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Device not found")
    return row


def _granted(db, tenant_id: str, device_id: str) -> list[str]:
    rows = db.execute(
        "SELECT tool_name FROM device_capabilities "
        "WHERE tenant_id=? AND device_id=? AND granted=TRUE",
        (tenant_id, device_id),
    ).fetchall()
    return sorted(str(row["tool_name"]) for row in rows)


def _known_tools(db, tenant_id: str) -> set[str]:
    rows = db.execute(
        "SELECT name FROM tool_definitions "
        "WHERE tenant_id=? AND transport='device' AND enabled=TRUE",
        (tenant_id,),
    ).fetchall()
    return {str(row["name"]) for row in rows}


def _validate_capabilities(db, tenant_id: str, requested: list[str]) -> list[str]:
    """只接受该租户已定义且 transport='device' 的工具，并去掉重复项。"""
    known = _known_tools(db, tenant_id)
    wanted = list(dict.fromkeys(name.strip() for name in requested if name.strip()))
    unknown = [name for name in wanted if name not in known]
    if unknown:
        raise HTTPException(
            400,
            "Unknown device capability: " + ", ".join(sorted(unknown))
            + "; available: " + (", ".join(sorted(known)) or "none"),
        )
    return wanted


def _token(tenant_id: str, device_id: str) -> str:
    try:
        return protocol.device_token(tenant_id, device_id)
    except RuntimeError as error:  # 没配密钥时派生会失败
        raise HTTPException(503, "IPX_INTERNAL_HMAC_SECRET is not configured") from error


def _iso(value) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def device_identity(
    x_device_tenant: str = Header(default="", alias="X-Device-Tenant"),
    x_device_id: str = Header(default="", alias="X-Device-Id"),
    x_device_token: str = Header(default="", alias="X-Device-Token"),
) -> Iterator[dict]:
    """设备身份认证：令牌与租户+设备 ID 在 HMAC 上绑定，客户端不能自报其它租户。

    与网关 ``hello`` 使用同一套派生规则，因此设备不需要额外的 API 账号；设备
    必须是 ``active``，待批准或已吊销都拒绝。
    """
    tenant_id = x_device_tenant.strip()
    device_id = x_device_id.strip()
    token = x_device_token.strip()
    if not tenant_id or not device_id or not token:
        raise HTTPException(401, "device credentials are required")
    try:
        uuid.UUID(device_id)
    except ValueError:
        raise HTTPException(401, "invalid device token") from None
    if not protocol.verify_device_token(tenant_id, device_id, token):
        raise HTTPException(401, "invalid device token")
    db = connect(tenant_id)
    try:
        row = db.execute(
            "SELECT id,status FROM devices WHERE id=? AND tenant_id=?",
            (device_id, tenant_id),
        ).fetchone()
        if row is None:
            raise HTTPException(401, "invalid device token")
        if str(row["status"]) != "active":
            raise HTTPException(403, "device is not active")
        yield {"tenant_id": tenant_id, "device_id": device_id, "db": db}
    finally:
        db.close()


@router.post("/api/devices/{device_id}/tool-catalog", response_model=DeviceToolCatalogPublish, response_model_exclude_unset=True)
def publish_device_tool_catalog(
    device_id: str,
    body: DeviceCatalogRequest,
    identity=Depends(device_identity),
):
    """设备上报本地 MCP 目录；revision 必须递增，登记后默认不绑定 Agent。"""
    if device_id != identity["device_id"]:
        raise HTTPException(403, "device id does not match the authenticated device")
    db = identity["db"]
    try:
        result = device_catalog.apply_catalog(
            db, identity["tenant_id"], device_id, body.model_dump(),
        )
        db.commit()
    except device_catalog.CatalogError as error:
        db.rollback()
        raise HTTPException(
            error.status_code,
            {"code": error.code, "message": error.message},
        ) from error
    except Exception:
        db.rollback()
        raise
    return result


@router.get("/api/devices/{device_id}/tool-catalog", response_model=DeviceToolCatalog, response_model_exclude_unset=True)
def get_device_tool_catalog(
    device_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """查看设备最近一次发布的目录；普通租户用户可读，写操作仍需设备身份。"""
    row = _device(db, auth["tenant"], device_id)
    snapshot = device_catalog.catalog_snapshot(db, auth["tenant"], device_id)
    return {**snapshot, "device_id": str(row["id"]), "device_name": row["name"]}


def _describe(row, capabilities: list[str], online: bool | None) -> dict:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "platform": row["platform"],
        "status": row["status"],
        "workspace": row["workspace"],
        "capabilities": capabilities,
        "online": online,
        "last_seen_at": _iso(row["last_seen_at"]),
        "created_at": _iso(row["created_at"]),
    }


@router.post("/api/devices", status_code=201, response_model=DeviceRegistered, response_model_exclude_unset=True)
def register_device(body: DeviceCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    """注册本机设备，产生一条待批准的配对请求。

    令牌会立即返回，但设备在管理员批准之前无法完成握手：注册表达的是"这台机器
    想接入"，批准才是"允许它执行"。
    """
    require_admin(db, auth)
    capabilities = _validate_capabilities(db, auth["tenant"], body.capabilities)
    device_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO devices(id,tenant_id,name,platform,status,workspace,fingerprint,created_by) "
        "VALUES(?,?,?,?,'pending',?,'',?)",
        (device_id, auth["tenant"], body.name.strip(), body.platform.strip(),
         body.workspace.strip(), auth["sub"]),
    )
    for tool in capabilities:
        db.execute(
            "INSERT INTO device_capabilities(tenant_id,device_id,tool_name,granted) "
            "VALUES(?,?,?,TRUE) ON CONFLICT (device_id,tool_name) DO UPDATE SET granted=TRUE",
            (auth["tenant"], device_id, tool),
        )
    audit(db, auth, "device.pair.request", "device", device_id,
          {"name": body.name, "capabilities": capabilities})
    db.commit()
    row = _device(db, auth["tenant"], device_id)
    return {
        **_describe(row, capabilities, False),
        # 令牌只在这里和"重新配对"接口返回；数据库里只有派生规则，没有副本。
        "token": _token(auth["tenant"], device_id),
    }


@router.post("/api/devices/{device_id}/approve", response_model=DeviceView, response_model_exclude_unset=True)
def approve_device_pairing(device_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """批准配对请求：之后设备才能连上网关并执行已授权能力。"""
    require_admin(db, auth)
    row = _device(db, auth["tenant"], device_id)
    if row["status"] == "revoked":
        raise HTTPException(409, "Device is revoked; register it again instead")
    if row["status"] == "active":
        raise HTTPException(409, "Device is already approved")
    changed = db.execute(
        "UPDATE devices SET status='active' WHERE id=? AND tenant_id=? AND status='pending'",
        (device_id, auth["tenant"]),
    ).rowcount
    if changed != 1:
        db.rollback()
        raise HTTPException(409, "Device status changed; refresh and retry")
    capabilities = _granted(db, auth["tenant"], device_id)
    audit(db, auth, "device.pair.approve", "device", device_id,
          {"capabilities": capabilities})
    db.commit()
    return _describe(_device(db, auth["tenant"], device_id), capabilities, None)


@router.post("/api/devices/{device_id}/reject", response_model=DeviceStatusResult, response_model_exclude_unset=True)
def reject_device_pairing(device_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """拒绝配对请求：设备转为 revoked，保留行与审计，不在列表里反复出现。"""
    require_admin(db, auth)
    row = _device(db, auth["tenant"], device_id)
    if row["status"] != "pending":
        raise HTTPException(409, "Only a pending device can be rejected")
    db.execute(
        "UPDATE devices SET status='revoked' WHERE id=? AND tenant_id=? AND status='pending'",
        (device_id, auth["tenant"]),
    )
    audit(db, auth, "device.pair.reject", "device", device_id)
    db.commit()
    return {"id": device_id, "status": "revoked"}


@router.get("/api/devices", response_model=DeviceListResponse, response_model_exclude_unset=True)
def list_devices(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    rows = db.execute(
        "SELECT id,name,platform,status,workspace,last_seen_at,created_by,created_at "
        "FROM devices WHERE tenant_id=? ORDER BY created_at DESC, id",
        (auth["tenant"],),
    ).fetchall()
    # 网关不可达时给 None 而不是 False：界面要能区分"没设备在线"和"问不到"。
    online = online_device_ids(auth["tenant"])
    devices = []
    for row in rows:
        # 待批准与已吊销的设备不可能在线，即使网关里还留着上一轮会话也不算。
        connected = (
            None if online is None
            else row["status"] == "active" and str(row["id"]) in online
        )
        devices.append(_describe(row, _granted(db, auth["tenant"], str(row["id"])), connected))
    return {
        "devices": devices,
        "gateway": "unreachable" if online is None else "ok",
    }


@router.patch("/api/devices/{device_id}", response_model=DeviceUpdated, response_model_exclude_unset=True)
def update_device(device_id: str, body: DeviceUpdateRequest,
                  auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    row = _device(db, auth["tenant"], device_id)

    fields: list[str] = []
    values: list = []
    for column, value in (
        ("name", body.name.strip() if body.name is not None else None),
        ("platform", body.platform.strip() if body.platform is not None else None),
        ("workspace", body.workspace.strip() if body.workspace is not None else None),
        ("status", body.status),
    ):
        if value is None:
            continue
        if column == "status":
            if value not in DEVICE_STATUSES - {"pending"}:
                raise HTTPException(400, "status must be active or revoked")
            # pending → active 只能走批准接口，否则"注册"和"批准"合并成一步。
            if value == "active" and row["status"] == "pending":
                raise HTTPException(400, "Use the approve endpoint to activate a pending device")
        fields.append(f"{column}=?")
        values.append(value)
    if not fields:
        raise HTTPException(400, "Nothing to update")

    values.extend([device_id, auth["tenant"]])
    db.execute(f"UPDATE devices SET {', '.join(fields)} WHERE id=? AND tenant_id=?", values)
    audit(db, auth, "device.update", "device", device_id,
          {"fields": sorted(field.split("=")[0] for field in fields)})
    db.commit()

    # 吊销必须立刻生效：只改状态不会让已建立的 WebSocket 断开。
    dropped = False
    if body.status == "revoked" and row["status"] != "revoked":
        dropped = disconnect_device(auth["tenant"], device_id)

    updated = _device(db, auth["tenant"], device_id)
    payload = _describe(updated, _granted(db, auth["tenant"], device_id), None)
    if body.status is not None:
        payload["disconnected"] = dropped
    return payload


@router.delete("/api/devices/{device_id}", response_model=DeviceStatusResult, response_model_exclude_unset=True)
def revoke_device(device_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """软吊销：保留行与审计历史，之后这条设备再也连不上。"""
    require_admin(db, auth)
    _device(db, auth["tenant"], device_id)
    db.execute(
        "UPDATE devices SET status='revoked' WHERE id=? AND tenant_id=?",
        (device_id, auth["tenant"]),
    )
    audit(db, auth, "device.revoke", "device", device_id)
    db.commit()
    return {
        "id": device_id,
        "status": "revoked",
        "disconnected": disconnect_device(auth["tenant"], device_id),
    }


@router.delete("/api/devices/{device_id}/purge", response_model=DevicePurged, response_model_exclude_unset=True)
def purge_device(device_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """物理删除设备：只允许删除已吊销的设备。

    与 ``DELETE /api/devices/{id}``（软吊销）不同，这里会真正删掉 devices 行；
    device_capabilities 与 device_requests 通过 ON DELETE CASCADE 一起清空，
    调用审计也随之消失。因此要求先吊销，给误操作留一道确认。
    """
    require_admin(db, auth)
    row = _device(db, auth["tenant"], device_id)
    if row["status"] != "revoked":
        raise HTTPException(409, "Revoke the device before deleting it")
    dropped = disconnect_device(auth["tenant"], device_id)
    audit(db, auth, "device.purge", "device", device_id, {"name": row["name"]})
    db.execute("DELETE FROM devices WHERE id=? AND tenant_id=?", (device_id, auth["tenant"]))
    db.commit()
    return {"id": device_id, "deleted": True, "disconnected": dropped}


@router.post("/api/devices/{device_id}/token", response_model=DeviceToken, response_model_exclude_unset=True)
def issue_device_token(device_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """重新配对：把派生令牌再给一次（重装客户端时用，不需要新建设备）。"""
    require_admin(db, auth)
    row = _device(db, auth["tenant"], device_id)
    if row["status"] == "pending":
        raise HTTPException(409, "Device is waiting for pairing approval")
    if row["status"] != "active":
        raise HTTPException(409, "Device is revoked; reactivate it before pairing again")
    audit(db, auth, "device.token.issue", "device", device_id)
    db.commit()
    return {"device_id": device_id, "token": _token(auth["tenant"], device_id)}


@router.put("/api/devices/{device_id}/capabilities", response_model=DeviceCapabilities, response_model_exclude_unset=True)
def set_device_capabilities(device_id: str, body: DeviceCapabilitiesRequest,
                            auth=Depends(current_user), db=Depends(get_db)):
    """用完整集合覆盖授权：集合里没有的工具会被真正收回，而不是留一条 granted=false。"""
    require_admin(db, auth)
    _device(db, auth["tenant"], device_id)
    capabilities = _validate_capabilities(db, auth["tenant"], body.capabilities)

    db.execute(
        "DELETE FROM device_capabilities WHERE tenant_id=? AND device_id=?",
        (auth["tenant"], device_id),
    )
    for tool in capabilities:
        db.execute(
            "INSERT INTO device_capabilities(tenant_id,device_id,tool_name,granted) "
            "VALUES(?,?,?,TRUE)",
            (auth["tenant"], device_id, tool),
        )
    audit(db, auth, "device.capabilities.set", "device", device_id,
          {"capabilities": capabilities})
    db.commit()

    # 在线设备的授权是握手时确定的：改完要断开，让它用新集合重新握手。
    dropped = disconnect_device(auth["tenant"], device_id)
    return {
        "id": device_id,
        "capabilities": capabilities,
        "disconnected": dropped,
        "reconnect_required": True,
    }


def _arguments(raw) -> dict:
    """`arguments_json` 是 jsonb，但连接层把它当文本取回来，这里统一解成对象。"""
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


@router.get("/api/devices/{device_id}/requests", response_model=DeviceRequestList, response_model_exclude_unset=True)
def list_device_requests(device_id: str, limit: int = 50, status: str | None = None,
                         auth=Depends(current_user), db=Depends(get_db)):
    """这台设备最近的下发审计：谁调了什么、成功与否、错误原因、耗时。

    只读：网关写行，管理端读行，两边都不在这里改状态。``device_id`` 先过租户
    校验，跨租户的 ID 一律 404，不会因为猜到一个 UUID 就泄露别人的调用记录。
    """
    require_admin(db, auth)
    _device(db, auth["tenant"], device_id)

    if status is not None and status not in REQUEST_STATUSES:
        raise HTTPException(
            400, "status must be one of " + ", ".join(sorted(REQUEST_STATUSES))
        )
    limit = min(max(limit, 1), 200)

    clauses = ["tenant_id=?", "device_id=?"]
    values: list = [auth["tenant"], device_id]
    if status is not None:
        clauses.append("status=?")
        values.append(status)
    values.append(limit)

    rows = db.execute(
        "SELECT id,tool_name,status,arguments_json,result_bytes,error,run_id,created_at,completed_at,"
        "(EXTRACT(EPOCH FROM (completed_at-created_at))*1000)::bigint AS duration_ms "
        f"FROM device_requests WHERE {' AND '.join(clauses)} "
        "ORDER BY created_at DESC, id LIMIT ?",
        values,
    ).fetchall()
    requests = []
    for row in rows:
        item = dict(row)
        # 参数原文只有一份：解成对象后就把字符串列去掉，避免同一份载荷发两遍。
        item["arguments"] = _arguments(item.pop("arguments_json"))
        requests.append(item)
    return {"device_id": device_id, "requests": requests}

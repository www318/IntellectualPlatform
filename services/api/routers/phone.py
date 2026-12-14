"""手机 H5 控制台：查看本租户设备并定向下发只读工具。

这一层只服务手机浏览器：权限与“本地设备”管理页一致（租户管理员），但接口形状
更窄——只列 active 设备、只允许该设备已授权的工具，并且每次都点名 ``device_id``，
避免网关按“工具”把调用投递到另一台设备。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from services.agent_runtime.device_tools import (
    DeviceError,
    call_device_tool,
    online_device_ids,
)
from services.api.database import get_db
from services.api.routers.common import audit, require_admin
from services.api.security import current_user

router = APIRouter()

#: 本地运行时默认只等 30 秒；手机端允许更短，避免页面一直转圈。
DEFAULT_TIMEOUT_MS = 30_000
MAX_TIMEOUT_MS = 60_000


class PhoneDeviceView(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    platform: str
    workspace: str | None = None
    capabilities: list[str] = []
    online: bool | None = None
    last_seen_at: str | None = None


class PhoneDevicesResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    devices: list[PhoneDeviceView]
    gateway: str


class PhoneInvokeResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    device_id: str
    tool: str
    result: Any = None


class PhoneInvokeRequest(BaseModel):
    tool: str = Field(min_length=1, max_length=120)
    arguments: dict = Field(default_factory=dict)
    timeout_ms: int = Field(default=DEFAULT_TIMEOUT_MS, ge=1000, le=MAX_TIMEOUT_MS)


def _device_or_404(db, tenant_id: str, device_id: str):
    row = db.execute(
        "SELECT id,name,platform,status,workspace,last_seen_at "
        "FROM devices WHERE id=? AND tenant_id=?",
        (device_id, tenant_id),
    ).fetchone()
    if row is None:
        # 跨租户的 ID 同样走 404，不泄露“这台设备存在但不属于你”。
        raise HTTPException(404, "Device not found")
    return row


def _granted(db, tenant_id: str, device_id: str) -> list[str]:
    rows = db.execute(
        "SELECT tool_name FROM device_capabilities "
        "WHERE tenant_id=? AND device_id=? AND granted=TRUE",
        (tenant_id, device_id),
    ).fetchall()
    return sorted(str(row["tool_name"]) for row in rows)


def _known_device_tool(db, tenant_id: str, tool: str) -> bool:
    return db.execute(
        "SELECT 1 FROM tool_definitions "
        "WHERE tenant_id=? AND name=? AND transport='device' AND enabled=TRUE",
        (tenant_id, tool),
    ).fetchone() is not None


def _validate_arguments(tool: str, arguments: dict) -> None:
    if not isinstance(arguments, dict):
        raise HTTPException(400, "arguments must be a JSON object")
    if tool == "local_read_file":
        path = arguments.get("path")
        if not isinstance(path, str) or not path.strip():
            raise HTTPException(400, "local_read_file requires a non-empty path")
    if tool == "local_list_dir" and "path" in arguments:
        if not isinstance(arguments.get("path"), str):
            raise HTTPException(400, "local_list_dir path must be a string")
    if tool == "local_search_files":
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise HTTPException(400, "local_search_files requires a non-empty query")
        if "path" in arguments and not isinstance(arguments.get("path"), str):
            raise HTTPException(400, "local_search_files path must be a string")
        if "max_results" in arguments and not isinstance(arguments.get("max_results"), int):
            raise HTTPException(400, "local_search_files max_results must be an integer")


def _iso(value) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


@router.get("/api/phone/devices", response_model=PhoneDevicesResponse, response_model_exclude_unset=True)
def list_phone_devices(auth=Depends(current_user), db=Depends(get_db)):
    """手机控制台可选的设备：只返回 active，且附带已授权能力与在线状态。"""
    require_admin(db, auth)
    rows = db.execute(
        "SELECT id,name,platform,status,workspace,last_seen_at FROM devices "
        "WHERE tenant_id=? AND status='active' ORDER BY name, id",
        (auth["tenant"],),
    ).fetchall()
    # 网关不可达时给 None 而不是 False：手机界面要能区分“没设备在线”和“问不到”。
    online = online_device_ids(auth["tenant"])
    return {
        "devices": [
            {
                "id": str(row["id"]),
                "name": row["name"],
                "platform": row["platform"],
                "workspace": row["workspace"],
                # Computer Use 只能经 Agent 审批执行，不在手机快捷工具里展示。
                "capabilities": [
                    name for name in _granted(db, auth["tenant"], str(row["id"]))
                    if not name.startswith("computer_")
                ],
                "online": None if online is None else str(row["id"]) in online,
                "last_seen_at": _iso(row["last_seen_at"]),
            }
            for row in rows
        ],
        "gateway": "unreachable" if online is None else "ok",
    }


@router.post("/api/phone/devices/{device_id}/invoke", response_model=PhoneInvokeResponse, response_model_exclude_unset=True)
async def invoke_phone_device(device_id: str, body: PhoneInvokeRequest,
                              auth=Depends(current_user), db=Depends(get_db)):
    """在点名的那台设备上执行一次已授权的只读工具，并留审计。"""
    require_admin(db, auth)
    device = _device_or_404(db, auth["tenant"], device_id)
    if device["status"] != "active":
        raise HTTPException(409, "Device is revoked; reactivate it before invoking")

    granted = _granted(db, auth["tenant"], device_id)
    if body.tool not in granted:
        raise HTTPException(
            400,
            f"{body.tool} is not granted to this device; granted: "
            + (", ".join(granted) or "none"),
        )
    if not _known_device_tool(db, auth["tenant"], body.tool):
        raise HTTPException(400, f"{body.tool} is not an enabled device tool")
    # 命令执行不能从手机的工具快捷入口直接下发：必须走 Agent 工具审批，
    # 让用户在审批页看到完整命令后再放行。
    if body.tool == "local_run_command" or body.tool.startswith("computer_"):
        raise HTTPException(
            403,
            f"{body.tool} must go through agent tool approval",
        )
    _validate_arguments(body.tool, body.arguments)

    # call_device_tool 内部是同步 httpx，放到线程池里跑，别让一次设备调用卡住事件循环。
    try:
        result = await run_in_threadpool(
            call_device_tool, auth["tenant"], body.tool, body.arguments,
            body.timeout_ms, None, device_id,
        )
    except DeviceError as error:
        audit(db, auth, "phone.device.invoke", "device", device_id, {
            "tool": body.tool,
            "timeout_ms": body.timeout_ms,
            "status": "failed",
            "error": str(error)[:500],
        })
        db.commit()
        raise HTTPException(502, str(error)) from None

    audit(db, auth, "phone.device.invoke", "device", device_id, {
        "tool": body.tool,
        "timeout_ms": body.timeout_ms,
        "status": "ok",
    })
    db.commit()
    return {"device_id": device_id, "tool": body.tool, "result": result}

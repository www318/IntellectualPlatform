"""设备网关：终止设备连接，并把服务端的工具调用转交过去。

两条入口：

* ``WS /device/ws`` —— 桌面端 / 本地运行时主动连上来，握手后保持长连接
* ``POST /internal/invoke`` —— API 进程请求"在用户那台机器上执行某工具"

两者之间只有帧转发，网关自己不做推理，也不缓存工具结果。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
import uuid

import httpx
from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from services.device_gateway import protocol
from services.device_gateway.presence import Presence, advertise_from_env
from services.device_gateway.registry import (
    DEFAULT_TIMEOUT_MS,
    DeviceFailed,
    DeviceSession,
    DeviceTimeout,
    DeviceUnavailable,
    registry,
)
from services.agent_runtime import device_catalog
from services.api.secrets import validate_startup

logger = logging.getLogger("ipx.device_gateway")

app = FastAPI(title="IPX Device Gateway", version="0.1.0")

#: 握手的宽限时间：连上却不说话连接会被直接关掉。
HELLO_TIMEOUT_SECONDS = 15.0


def _build_presence() -> Presence:
    """多副本时才需要共享在线表；没配 Redis 就是单副本，行为与以前一致。"""
    redis_url = os.getenv("IPX_DEVICE_PRESENCE_REDIS", "").strip()
    if not redis_url:
        return Presence()
    port = int(os.getenv("IPX_DEVICE_GATEWAY_PORT", "8110"))
    return Presence(redis_url, advertise_from_env(port))


presence = _build_presence()


def _load_device(tenant_id: str, device_id: str):
    """同步读设备行与已授权能力；调用方放到线程里执行。"""
    from services.api import database

    db = database.connect(tenant_id)
    try:
        row = db.execute(
            "SELECT id,status,workspace,platform FROM devices WHERE id=? AND tenant_id=?",
            (device_id, tenant_id),
        ).fetchone()
        capabilities = db.execute(
            "SELECT tool_name FROM device_capabilities "
            "WHERE tenant_id=? AND device_id=? AND granted=TRUE",
            (tenant_id, device_id),
        ).fetchall()
        return row, {str(item["tool_name"]) for item in capabilities}
    finally:
        db.close()


def _touch_device(tenant_id: str, device_id: str, workspace: str, platform: str) -> None:
    from services.api import database

    db = database.connect(tenant_id)
    try:
        db.execute(
            "UPDATE devices SET last_seen_at=CURRENT_TIMESTAMP, workspace=?, platform=? "
            "WHERE id=? AND tenant_id=?",
            (workspace, platform, device_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()


def _record_request(tenant_id: str, device_id: str | None, tool: str, status: str,
                    arguments: dict, error: str, result_bytes: int, run_id: str | None,
                    elapsed_ms: int) -> None:
    from services.api import database

    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO device_requests(id,tenant_id,device_id,tool_name,status,arguments_json,"
            "result_bytes,error,run_id,completed_at) VALUES(?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)",
            (str(uuid.uuid4()), tenant_id, device_id, tool, status,
             json.dumps(arguments, ensure_ascii=False, default=str)[:8000],
             result_bytes, (error or "")[:1000] or None, run_id),
        )
        db.commit()
    except Exception:  # 审计失败不能反过来让调用失败
        logger.exception("could not record device request")
    finally:
        db.close()


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "devices": len(registry.online_all())}


@app.websocket("/device/ws")
async def device_socket(websocket: WebSocket) -> None:
    await websocket.accept()
    lock = asyncio.Lock()

    async def send(frame: dict) -> None:
        async with lock:
            await websocket.send_text(protocol.encode(frame))

    async def close() -> None:
        # 管理员吊销设备时由 `POST /internal/devices/{id}/disconnect` 触发；
        # 与 send 共用同一把锁，避免在写帧的中间把连接关掉。
        async with lock:
            await websocket.close(code=4403, reason="device was revoked")

    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=HELLO_TIMEOUT_SECONDS)
    except (asyncio.TimeoutError, WebSocketDisconnect):
        await websocket.close(code=4408)
        return

    try:
        hello = protocol.decode(raw)
    except protocol.FrameError:
        await websocket.close(code=4400)
        return

    tenant_id = str(hello.get("tenant") or "")
    device_id = str(hello.get("device_id") or "")
    token = str(hello.get("token") or "")
    if hello.get("type") != protocol.HELLO or not tenant_id or not device_id \
            or not protocol.verify_device_token(tenant_id, device_id, token):
        await send({"type": protocol.HELLO_REJECTED, "reason": "invalid device token"})
        await websocket.close(code=4403)
        return

    row, granted = await asyncio.to_thread(_load_device, tenant_id, device_id)
    if row is None or row["status"] != "active":
        # pending 是"已注册、等管理员批准"：令牌已经发出，但还不允许执行任何工具。
        reason = (
            "device is waiting for pairing approval"
            if row is not None and row["status"] == "pending"
            else "device is not registered or has been revoked"
        )
        await send({"type": protocol.HELLO_REJECTED, "reason": reason})
        await websocket.close(code=4403)
        return

    announced = {str(item) for item in (hello.get("capabilities") or [])}
    capabilities = announced & granted
    if not capabilities:
        await send({"type": protocol.HELLO_REJECTED,
                    "reason": "no granted capability is announced by this device"})
        await websocket.close(code=4403)
        return

    workspace = str(hello.get("workspace") or "")
    platform = str(hello.get("platform") or "")
    client_features = {
        str(item) for item in (hello.get("features") or []) if isinstance(item, str)
    }
    features = (
        [protocol.LOCAL_MCP_CATALOG_FEATURE]
        if protocol.LOCAL_MCP_CATALOG_FEATURE in client_features
        else []
    )
    session = registry.register(DeviceSession(
        device_id=device_id, tenant_id=tenant_id, workspace=workspace,
        platform=platform, capabilities=capabilities, send=send, close=close,
    ))
    renewer: asyncio.Task | None = None
    # 清理必须从注册那一刻起保证：客户端完全可能握完手立刻掉线，这时连接会在
    # 进入下面的接收循环之前就被取消。若 try 只包住接收循环，这条会话会永远留在
    # 在线表里，之后所有调用都会被投递到一个已经断开的 socket。
    try:
        # 先把登记写进共享在线表，再回 hello_ok：否则这一刻正好落在别的副本上的
        # 调用会以为设备离线。
        if presence.enabled:
            await presence.claim(tenant_id, device_id, capabilities)
            renewer = asyncio.create_task(presence.keep_alive(tenant_id, device_id, capabilities))
        await asyncio.to_thread(_touch_device, tenant_id, device_id, workspace, platform)
        logger.info("device %s connected for tenant %s with %s",
                    device_id, tenant_id, sorted(capabilities))
        await send({"type": protocol.HELLO_OK, "device_id": device_id,
                    "capabilities": sorted(capabilities), "features": features})

        while True:
            raw = await websocket.receive_text()
            try:
                frame = protocol.decode(raw)
            except protocol.FrameError:
                continue
            kind = frame.get("type")
            if kind == protocol.RESULT:
                delivered = registry.deliver(session, str(frame.get("request_id") or ""), frame)
                if not delivered:
                    logger.warning("device %s returned an unknown request id", device_id)
            elif kind == protocol.CATALOG:
                if protocol.LOCAL_MCP_CATALOG_FEATURE not in features:
                    await send({"type": protocol.CATALOG_REJECTED,
                                "code": "CATALOG_UNSUPPORTED",
                                "reason": "client did not negotiate local_mcp_catalog"})
                    continue
                catalog = frame.get("catalog")
                if not isinstance(catalog, dict):
                    catalog = {key: frame.get(key) for key in ("revision", "services")}
                try:
                    summary = await asyncio.to_thread(
                        device_catalog.publish, tenant_id, device_id, catalog,
                    )
                except device_catalog.CatalogError as error:
                    await send({"type": protocol.CATALOG_REJECTED,
                                "code": error.code, "reason": error.message})
                except Exception:
                    logger.exception("device %s catalog publish failed", device_id)
                    await send({"type": protocol.CATALOG_REJECTED,
                                "code": "CATALOG_FAILED",
                                "reason": "catalog publish failed"})
                else:
                    await send({"type": protocol.CATALOG_OK, **summary})
            elif kind == protocol.PING:
                await send({"type": protocol.PONG})
    except WebSocketDisconnect:
        pass
    finally:
        if renewer is not None:
            renewer.cancel()
        registry.unregister(session)
        if presence.enabled:
            # 取消路径上直接 await 会立刻再抛 CancelledError；shield 让清除登记
            # 继续跑完。清不掉也只是多等一个 TTL，不会让设备一直"在线"。
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(presence.release(tenant_id, device_id))
        logger.info("device %s disconnected", device_id)


class InvokeBody(BaseModel):
    tenant_id: str = Field(min_length=1)
    tool: str = Field(min_length=1)
    arguments: dict = Field(default_factory=dict)
    timeout_ms: int = Field(default=DEFAULT_TIMEOUT_MS, ge=1000, le=300_000)
    run_id: str | None = None
    #: 指定设备时只投递给这一台；为空保持按工具选择负载最轻设备的行为。
    device_id: str | None = None
    #: 设备目录路由；有值时该工具只在指定设备的本地 MCP 服务里执行。
    route: dict | None = None
    execution_context: dict | None = None


def _require_internal(token: str) -> None:
    if not protocol.verify_internal(token):
        raise HTTPException(403, "forbidden")


async def _dispatch(body: InvokeBody, session: DeviceSession | None,
                    *, strict_device: bool = False) -> dict:
    """在选定的会话上执行一次调用并落审计。

    ``strict_device`` 表示调用方点名了设备：此时 ``session`` 为空就按离线处理，
    绝不能退回“按工具挑一台”，否则手机端选 A 可能在 B 上执行。
    """
    started = time.monotonic()
    device_id = session.device_id if session else (body.device_id or "")
    status = "failed"
    result = None
    error = ""
    try:
        if strict_device and session is None:
            raise DeviceUnavailable(f"no online device with id {body.device_id}")
        result = await registry.invoke(
            body.tenant_id, body.tool, body.arguments, body.timeout_ms,
            session=session, route=body.route, execution_context=body.execution_context,
        )
        status = "ok"
        return {"result": result, "device_id": device_id}
    except DeviceUnavailable as error_:  # 没有在线设备
        status, error = "offline", str(error_)
        raise HTTPException(404, error) from None
    except DeviceTimeout as error_:
        status, error = "timeout", str(error_)
        raise HTTPException(504, error) from None
    except DeviceFailed as error_:
        status, error = "failed", str(error_)
        raise HTTPException(502, error) from None
    except Exception as error_:
        error = f"{type(error_).__name__}: {error_}"
        raise
    finally:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        size = len(str(result).encode("utf-8")) if result is not None else 0
        # 没有在线设备时 device_id 为空：审计行仍然要落库（status='offline'），
        # 但不能编一个不存在的设备 ID 出来撞外键。
        await asyncio.to_thread(
            _record_request, body.tenant_id, device_id or None,
            body.tool, status, body.arguments, error, size, body.run_id, elapsed_ms,
        )


async def _forward(instance: str, body: InvokeBody) -> dict | None:
    """把调用交给持有设备连接的副本；失败返回 None，由调用方退回离线语义。"""
    try:
        headers = {"X-IPX-Internal": protocol.internal_token()}
    except RuntimeError:
        return None
    timeout = httpx.Timeout(connect=3.0, read=body.timeout_ms / 1000 + 5.0,
                            write=10.0, pool=3.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{instance.rstrip('/')}/internal/forward",
                json=body.model_dump(), headers=headers,
            )
    except httpx.HTTPError as error:
        logger.warning("could not forward to %s: %s", instance, error)
        return None
    if response.status_code != 200:
        logger.warning("forwarding to %s returned %s", instance, response.status_code)
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) and "result" in payload else None


@app.post("/internal/invoke")
async def invoke(body: InvokeBody, x_ipx_internal: str = Header(default="")) -> dict:
    _require_internal(x_ipx_internal)

    if body.device_id:
        # 调用方点名了设备：只认这一台，找不到就按离线返回，不退回按工具挑选。
        session = next(
            (item for item in registry.online(body.tenant_id)
             if item.device_id == body.device_id),
            None,
        )
        if session is not None:
            return await _dispatch(body, session, strict_device=True)
        owner = await presence.owner(body.tenant_id, body.device_id)
        if owner:
            forwarded = await _forward(owner, body)
            if forwarded is not None:
                logger.info("forwarded %s to %s (device %s)",
                            body.tool, owner, body.device_id)
                return forwarded
        return await _dispatch(body, None, strict_device=True)

    # 先选会话，让审计里的 device_id 与实际执行的那台一致；
    # 选中的会话再传回 invoke，避免两次 pick 选到不同设备。
    session = registry.pick(body.tenant_id, body.tool)
    if session is not None:
        return await _dispatch(body, session)

    # 本机没有：设备可能连在别的副本上，转发给持有连接的那台。
    for device_id, instance in await presence.candidates(body.tenant_id, body.tool):
        forwarded = await _forward(instance, body)
        if forwarded is not None:
            logger.info("forwarded %s to %s (device %s)", body.tool, instance, device_id)
            return forwarded
    # 本地与远端都没有：照常按离线处理（含审计）。
    return await _dispatch(body, None)


@app.post("/internal/forward")
async def forward(body: InvokeBody, x_ipx_internal: str = Header(default="")) -> dict:
    """其它副本转来的调用：只在本机执行，不再转发（否则会形成环）。"""
    _require_internal(x_ipx_internal)
    if body.device_id:
        session = next(
            (item for item in registry.online(body.tenant_id)
             if item.device_id == body.device_id),
            None,
        )
        return await _dispatch(body, session, strict_device=True)
    return await _dispatch(body, registry.pick(body.tenant_id, body.tool))


@app.get("/internal/devices")
async def list_devices(tenant_id: str, x_ipx_internal: str = Header(default="")) -> dict:
    _require_internal(x_ipx_internal)
    devices = [item.describe() for item in registry.online(tenant_id)]
    if presence.enabled:
        local = {item["device_id"] for item in devices}
        for entry in await presence.entries(tenant_id):
            if entry["device_id"] in local:
                continue
            devices.append({
                "device_id": entry["device_id"], "tenant_id": tenant_id,
                "platform": "", "workspace": "",
                "capabilities": entry.get("capabilities") or [],
                "pending": 0, "instance": entry.get("instance"),
            })
    return {"devices": devices}


async def _forward_disconnect(instance: str, tenant_id: str, device_id: str) -> bool:
    try:
        headers = {"X-IPX-Internal": protocol.internal_token()}
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.post(
                f"{instance.rstrip('/')}/internal/devices/{device_id}/disconnect",
                params={"tenant_id": tenant_id}, headers=headers,
            )
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("could not forward a disconnect to %s: %s", instance, error)
        return False
    if response.status_code != 200:
        return False
    return bool(response.json().get("disconnected"))


@app.post("/internal/devices/{device_id}/disconnect")
async def disconnect_device(device_id: str, tenant_id: str,
                            x_ipx_internal: str = Header(default="")) -> dict:
    """吊销后立刻断开这台设备；不在线时返回 ``disconnected=false``。"""
    _require_internal(x_ipx_internal)
    dropped = await registry.disconnect(tenant_id, device_id)
    if not dropped:
        # 设备连在别的副本上：让持有连接的那台去关。
        owner = await presence.owner(tenant_id, device_id)
        if owner:
            dropped = await _forward_disconnect(owner, tenant_id, device_id)
    if dropped:
        logger.info("device %s was dropped by an administrator", device_id)
    return {"disconnected": dropped}


def main() -> None:
    import uvicorn

    logging.basicConfig(level=os.getenv("IPX_LOG_LEVEL", "INFO"))
    # 设备令牌与内部令牌都由 IPX_INTERNAL_HMAC_SECRET 派生（见 protocol._key）。
    validate_startup(required=("IPX_INTERNAL_HMAC_SECRET",))
    uvicorn.run(
        "services.device_gateway.server:app",
        host=os.getenv("IPX_DEVICE_GATEWAY_HOST", "0.0.0.0"),
        port=int(os.getenv("IPX_DEVICE_GATEWAY_PORT", "8110")),
    )


if __name__ == "__main__":
    main()

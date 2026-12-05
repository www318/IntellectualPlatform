"""把 ``transport='device'`` 的工具调用投递到用户自己的机器上。

执行发生在设备侧，网关只做帧转发；这一层负责"调用网关 + 把网关的状态码翻译成
执行器能理解的异常"，让 JSON-RPC 路径和审批路径共用同一份逻辑，而不是各自
拼一次 HTTP。

网关以单实例部署（见 ``services/device_gateway/registry.py`` 的说明），所以这里
只需要一个内部地址，不需要做设备连接的服务发现。
"""
from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from services.device_gateway import protocol

logger = logging.getLogger("ipx.device_tools")

#: 与网关的 DEFAULT_TIMEOUT_MS 保持一致：调用方不传就是等 30 秒。
DEFAULT_TIMEOUT_MS = 30_000


class DeviceError(RuntimeError):
    """设备调用没有完成：离线、超时或设备侧执行失败。"""


def gateway_url() -> str:
    return os.getenv("IPX_DEVICE_GATEWAY_URL", "http://device-gateway:8110").rstrip("/")


def online_device_ids(tenant_id: str, timeout: float = 2.0) -> set[str] | None:
    """当前在线设备 ID 集合；网关不可用时返回 None。

    设备列表接口是给人看的，网关挂了不该让整个页面 500，所以这里把"网关不可达"
    和"没有设备在线"区分开，由调用方决定怎么展示。
    """
    try:
        headers = {"X-IPX-Internal": protocol.internal_token()}
    except RuntimeError:
        return None
    try:
        response = httpx.get(
            f"{gateway_url()}/internal/devices",
            params={"tenant_id": tenant_id},
            headers=headers,
            timeout=timeout,
        )
        if response.status_code != 200:
            logger.warning("device gateway returned %s for the device list", response.status_code)
            return None
        devices = response.json().get("devices") or []
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("device gateway is unreachable: %s", error)
        return None
    return {str(item.get("device_id")) for item in devices if isinstance(item, dict)}


def disconnect_device(tenant_id: str, device_id: str, timeout: float = 3.0) -> bool:
    """让网关立刻断开某台设备；返回网关是否确认执行。

    吊销一台正在连接的设备时，只改数据库状态不会让已经建立的 WebSocket 失效，
    必须由网关把连接关掉。失败不抛出：调用方已经完成了吊销，断开是尽力而为。
    """
    try:
        headers = {"X-IPX-Internal": protocol.internal_token()}
        response = httpx.post(
            f"{gateway_url()}/internal/devices/{device_id}/disconnect",
            params={"tenant_id": tenant_id},
            headers=headers,
            timeout=timeout,
        )
    except (RuntimeError, httpx.HTTPError) as error:
        logger.warning("could not ask the gateway to drop device %s: %s", device_id, error)
        return False
    return response.status_code == 200


def call_device_tool(tenant_id: str, tool_name: str, arguments: dict[str, Any],
                     timeout_ms: int = DEFAULT_TIMEOUT_MS,
                     run_id: str | None = None,
                     device_id: str | None = None,
                     route: dict[str, Any] | None = None,
                     execution_context: dict[str, Any] | None = None) -> Any:
    """在租户的某台在线设备上执行工具，返回设备的 result。

    失败一律抛出 ``DeviceError``：调用方（``mcp.py`` / 审批路径）已经有把异常
    落成 ``tool_executions.status='failed'`` 的统一处理，这里不再区分错误类型
    堆栈，只保证消息能说清是哪一步出的问题。
    """
    url = f"{gateway_url()}/internal/invoke"
    try:
        headers = {"X-IPX-Internal": protocol.internal_token()}
    except RuntimeError as error:  # 未配置 IPX_INTERNAL_HMAC_SECRET
        raise DeviceError(str(error)) from error

    # 读超时要比设备自己的期限更宽，否则网关还没回 504，API 先断了。
    timeout = httpx.Timeout(connect=5.0, read=timeout_ms / 1000 + 5.0,
                            write=10.0, pool=5.0)
    payload = {
        "tenant_id": tenant_id,
        "tool": tool_name,
        "arguments": arguments,
        "timeout_ms": timeout_ms,
        "run_id": run_id,
    }
    if device_id:
        # 手机端点名了设备就必须在那台执行；不传时保持按工具挑选的旧行为。
        payload["device_id"] = device_id
    if route:
        # 目录工具必须落到上报它的那台设备与本地 MCP 服务；设备侧再校验修订。
        payload["route"] = route
        payload.setdefault("device_id", route.get("device_id"))
    if execution_context:
        # Device-local path and policy are sourced from the validated Worktree
        # row, never copied from Agent or model arguments.
        payload["execution_context"] = execution_context
    try:
        response = httpx.post(url, json=payload, headers=headers, timeout=timeout)
    except httpx.HTTPError as error:
        raise DeviceError(f"device gateway is unreachable: {error}") from error

    if response.status_code == 404:
        raise DeviceError(_detail(response, f"no online device provides {tool_name}"))
    if response.status_code == 504:
        raise DeviceError(_detail(response, f"device did not answer {tool_name} in time"))
    if response.status_code == 502:
        raise DeviceError(_detail(response, f"device failed to run {tool_name}"))
    if response.status_code >= 400:
        raise DeviceError(
            f"device gateway returned {response.status_code}: {_detail(response, '')}".rstrip(": ")
        )

    try:
        body = response.json()
    except ValueError as error:
        raise DeviceError("device gateway returned a non-json body") from error
    if not isinstance(body, dict) or "result" not in body:
        raise DeviceError("device gateway returned no result")
    logger.info("device %s ran %s for tenant %s", body.get("device_id"), tool_name, tenant_id)
    return body["result"]


def _detail(response: httpx.Response, fallback: str) -> str:
    """FastAPI 把原因放在 ``detail`` 里；没有就用调用方给的兜底文案。"""
    try:
        body = response.json()
    except ValueError:
        return fallback
    detail = body.get("detail") if isinstance(body, dict) else None
    return str(detail or fallback)

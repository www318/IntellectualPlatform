"""设备通道的帧格式与设备令牌。

协议刻意做得很窄：握手、调用、结果、心跳四种帧。窄协议意味着桌面端、本地
运行时和测试替身可以各自独立实现，出问题时也只需要看一条消息。
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from services.api.secrets import secret

#: 设备 → 服务端
HELLO = "hello"
#: 服务端 → 设备
HELLO_OK = "hello_ok"
HELLO_REJECTED = "hello_rejected"
#: 服务端 → 设备
INVOKE = "invoke"
#: 设备 → 服务端
RESULT = "result"
PING = "ping"
PONG = "pong"
#: 设备 → 服务端：上报本地 MCP 目录（§6.5）
CATALOG = "catalog"
#: 服务端 → 设备
CATALOG_OK = "catalog_ok"
CATALOG_REJECTED = "catalog_rejected"

#: 握手能力位：只有声明该能力的客户端才允许发送 catalog 帧。
LOCAL_MCP_CATALOG_FEATURE = "local_mcp_catalog"

#: 单帧上限。结果本身另有一层字节预算（IPX_TOOL_MAX_RESULT_BYTES）。
MAX_FRAME_BYTES = 2_000_000


class FrameError(ValueError):
    """帧不是合法 JSON，或缺少必需字段。"""


def _key() -> bytes:
    value = secret("IPX_INTERNAL_HMAC_SECRET") or secret("IPX_SECRET_KEY")
    if not value:
        raise RuntimeError("the device channel requires IPX_INTERNAL_HMAC_SECRET")
    return value.encode("utf-8")


def device_token(tenant_id: str, device_id: str) -> str:
    """由租户与设备 ID 确定性派生。

    不需要额外存一张 token 表：轮换 ``IPX_INTERNAL_HMAC_SECRET`` 即吊销所有
    设备，单台吊销走 ``devices.status='revoked'``。
    """
    message = f"ipx-device:{tenant_id}:{device_id}".encode()
    return hmac.new(_key(), message, hashlib.sha256).hexdigest()


def verify_device_token(tenant_id: str, device_id: str, token: str) -> bool:
    try:
        expected = device_token(tenant_id, device_id)
    except RuntimeError:
        return False
    return hmac.compare_digest(expected, str(token or ""))


def internal_token() -> str:
    """API 进程调用网关内部接口时使用的共享密钥。"""
    return hmac.new(_key(), b"ipx-device-gateway", hashlib.sha256).hexdigest()


def verify_internal(token: str) -> bool:
    try:
        return hmac.compare_digest(internal_token(), str(token or ""))
    except RuntimeError:
        return False


def encode(frame: dict[str, Any]) -> str:
    text = json.dumps(frame, ensure_ascii=False, separators=(",", ":"))
    if len(text.encode("utf-8")) > MAX_FRAME_BYTES:
        raise FrameError("frame exceeds the size limit")
    return text


def decode(raw: str) -> dict[str, Any]:
    if len(raw.encode("utf-8")) > MAX_FRAME_BYTES:
        raise FrameError("frame exceeds the size limit")
    try:
        frame = json.loads(raw)
    except ValueError as error:
        raise FrameError("frame is not valid json") from error
    if not isinstance(frame, dict) or not isinstance(frame.get("type"), str):
        raise FrameError("frame must be an object with a type")
    return frame

"""插件 Runtime 的帧协议：长度前缀 JSON（Unix Socket 上的请求/响应）。

帧格式（v1，冻结）::

    +-------------+------------------+
    | u32 BE 长度 | UTF-8 JSON body  |
    +-------------+------------------+

* 双方都必须先写长度再写 body；长度上限 ``MAX_FRAME_BYTES``，超限直接断开，
  不做「先分配再判断」——恶意或失控插件不能用一个 4GB 长度头拖垮宿主；
* body 必须是 JSON object；响应约定 ``{"id": ..., "ok": true, "result": ...}``
  或 ``{"id": ..., "ok": false, "error": {"code", "message"}}``；
* 帧协议只管传输，方法语义（``plugin.hello`` 等）在 SDK 与 Runtime 侧。
"""
from __future__ import annotations

import asyncio
import json
import struct
from typing import Any, Mapping

#: 单帧上限 1 MiB：插件工具的入参与结果都应远小于该值。
MAX_FRAME_BYTES = 1 << 20

_HEADER = struct.Struct(">I")

#: 与 manifest-spec.md 的方法面对齐（WP9 SDK 实现服务端）。
RPC_METHODS = frozenset({
    "plugin.hello",
    "plugin.health",
    "plugin.list_tools",
    "plugin.call_tool",
    "plugin.invoke_hook",
})


class RpcFrameError(ValueError):
    """帧损坏、超限或不是 JSON object。"""


def encode_frame(payload: Mapping[str, Any], *, max_bytes: int = MAX_FRAME_BYTES) -> bytes:
    """把一个 JSON object 编码为 ``u32 BE 长度 + UTF-8 body``。"""
    if not isinstance(payload, Mapping):
        raise RpcFrameError("frame payload must be a JSON object")
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > max_bytes:
        raise RpcFrameError(
            f"frame of {len(body)} bytes exceeds the {max_bytes} byte limit"
        )
    return _HEADER.pack(len(body)) + body


def decode_frame(body: bytes, *, max_bytes: int = MAX_FRAME_BYTES) -> dict[str, Any]:
    """解析帧 body；必须是 JSON object。"""
    if len(body) > max_bytes:
        raise RpcFrameError(f"frame of {len(body)} bytes exceeds the {max_bytes} byte limit")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise RpcFrameError(f"frame is not valid UTF-8 JSON: {error}") from error
    if not isinstance(payload, dict):
        raise RpcFrameError("frame payload must be a JSON object")
    return payload


async def read_frame(
    reader: asyncio.StreamReader, *, max_bytes: int = MAX_FRAME_BYTES,
) -> dict[str, Any]:
    """从流中读取一帧；连接关闭抛 ``asyncio.IncompleteReadError``。

    长度头先于 body 校验：超限帧在分配 body 之前就被拒绝。
    """
    try:
        header = await reader.readexactly(_HEADER.size)
    except asyncio.IncompleteReadError as error:
        if not error.partial:
            raise  # 干净的对端关闭
        raise RpcFrameError("connection closed mid-header") from error
    (length,) = _HEADER.unpack(header)
    if length > max_bytes:
        raise RpcFrameError(f"frame length {length} exceeds the {max_bytes} byte limit")
    try:
        body = await reader.readexactly(length)
    except asyncio.IncompleteReadError as error:
        raise RpcFrameError("connection closed mid-body") from error
    return decode_frame(body, max_bytes=max_bytes)


async def write_frame(
    writer: asyncio.StreamWriter, payload: Mapping[str, Any], *,
    max_bytes: int = MAX_FRAME_BYTES,
) -> None:
    """编码并写出一帧，随后 ``drain``。"""
    writer.write(encode_frame(payload, max_bytes=max_bytes))
    await writer.drain()


def response(request_id: Any, result: Any) -> dict[str, Any]:
    return {"id": request_id, "ok": True, "result": result}


def error_response(request_id: Any, code: str, message: str) -> dict[str, Any]:
    return {"id": request_id, "ok": False, "error": {"code": code, "message": message}}

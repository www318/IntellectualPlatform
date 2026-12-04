"""宿主侧 RPC 客户端（Unix Socket，长度前缀 JSON，v1）。"""
from __future__ import annotations

import asyncio
import itertools
import time
from pathlib import Path
from typing import Any, Mapping

from packages.plugin_spec.rpc import (
    MAX_FRAME_BYTES,
    RpcFrameError,
    read_frame,
    write_frame,
)


class RpcError(RuntimeError):
    """插件返回错误或连接异常。"""

    def __init__(self, message: str, *, code: str = "rpc_error") -> None:
        super().__init__(message)
        self.code = code


class RpcClient:
    """按请求发起短连接调用；每调用一个连接，天然规避粘包与状态错乱。"""

    def __init__(self, socket_path: Path | str, *, max_frame: int = MAX_FRAME_BYTES) -> None:
        self.socket_path = str(socket_path)
        self.max_frame = max_frame
        self._ids = itertools.count(1)

    async def call(
        self, method: str, params: Mapping[str, Any] | None = None, *,
        timeout: float = 10.0,
    ) -> Any:
        request_id = next(self._ids)
        payload = {"id": request_id, "method": method, "params": dict(params or {})}
        started = time.monotonic()
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(self.socket_path), timeout=timeout,
            )
        except (OSError, asyncio.TimeoutError) as error:
            raise RpcError(
                f"cannot connect to plugin socket {self.socket_path}: {error}",
                code="unavailable",
            ) from error
        try:
            await asyncio.wait_for(
                write_frame(writer, payload, max_bytes=self.max_frame),
                timeout=timeout,
            )
            response = await asyncio.wait_for(
                read_frame(reader, max_bytes=self.max_frame), timeout=timeout,
            )
        except asyncio.TimeoutError as error:
            raise RpcError(
                f"{method} timed out after {timeout}s", code="timeout",
            ) from error
        except asyncio.IncompleteReadError as error:
            # 对端在响应前干净关闭：连接层面的失败，不是帧格式问题。
            raise RpcError(
                "plugin closed the connection before responding",
                code="unavailable",
            ) from error
        except RpcFrameError as error:
            raise RpcError(f"malformed response: {error}", code="bad_frame") from error
        except (ConnectionResetError, BrokenPipeError, OSError) as error:
            raise RpcError(f"connection lost: {error}", code="unavailable") from error
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (OSError, ConnectionError):  # pragma: no cover
                pass
        elapsed_ms = (time.monotonic() - started) * 1000

        if response.get("id") != request_id:
            raise RpcError("response id mismatch", code="id_mismatch")
        if not response.get("ok"):
            error = response.get("error") or {}
            raise RpcError(
                str(error.get("message", "plugin returned an error")),
                code=str(error.get("code", "plugin_error")),
            )
        result = response.get("result")
        if isinstance(result, dict):
            result.setdefault("_latency_ms", round(elapsed_ms, 3))
        return result

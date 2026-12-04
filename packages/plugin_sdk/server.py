"""Unix socket RPC 服务端（v1 帧协议，PLG-09）。

帧格式与宿主侧完全同源（``packages.plugin_spec.rpc``）：u32 大端长度 +
UTF-8 JSON，短连接请求-响应（一连接一调用）。插件侧只做纯被动响应：
不主动连宿主、不持久连接——宿主崩溃重连零成本。
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import traceback
from pathlib import Path
from typing import Any

from packages.plugin_spec.rpc import (
    MAX_FRAME_BYTES,
    RpcFrameError,
    error_response,
    read_frame,
    response,
    write_frame,
)

logger = logging.getLogger("ipx.plugin.sdk")


class PluginServer:
    """把 ``PluginApp.handle`` 暴露在 Unix socket 上。"""

    def __init__(self, app: Any, socket_path: str | Path, *,
                 max_frame: int = MAX_FRAME_BYTES) -> None:
        self.app = app
        self.socket_path = Path(socket_path)
        self.max_frame = max_frame
        self._server: asyncio.AbstractServer | None = None

    # ------------------------------------------------------------------
    async def start(self) -> None:
        """绑定 socket 并开始接受连接（测试用；serve 走 run）。"""
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            self.socket_path.unlink()
        self._server = await asyncio.start_unix_server(
            self._handle, path=str(self.socket_path),
        )

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self._cleanup_socket()

    def _cleanup_socket(self) -> None:
        try:
            if self.socket_path.exists():
                self.socket_path.unlink()
        except OSError:  # pragma: no cover - 竞态清理
            pass

    async def serve_forever(self) -> None:
        if self._server is None:
            await self.start()
        assert self._server is not None
        async with self._server:
            await self._server.serve_forever()

    def run(self, *, install_signals: bool = True) -> None:
        """阻塞运行；SIGTERM/SIGINT 关闭服务并清理 socket。"""
        asyncio.run(self._run(install_signals=install_signals))

    async def _run(self, *, install_signals: bool) -> None:
        loop = asyncio.get_running_loop()
        if install_signals:
            for sig in (signal.SIGTERM, signal.SIGINT):
                try:
                    loop.add_signal_handler(sig, self._request_shutdown)
                except (NotImplementedError, RuntimeError):  # pragma: no cover
                    pass
        try:
            await self.serve_forever()
        except asyncio.CancelledError:  # pragma: no cover - shutdown path
            pass
        finally:
            await self.close()

    def _request_shutdown(self) -> None:
        if self._server is not None:
            self._server.close()

    # ------------------------------------------------------------------
    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
    ) -> None:
        try:
            try:
                frame = await read_frame(reader, max_bytes=self.max_frame)
            except (RpcFrameError, asyncio.IncompleteReadError, ValueError):
                return
            request_id = frame.get("id")
            method = frame.get("method")
            params = frame.get("params") or {}
            try:
                result = self.app.handle(method, params)
                payload = response(request_id, result)
            except Exception as error:  # noqa: BLE001 - 协议要求回错误帧
                logger.debug(
                    "plugin method %s failed: %s", method,
                    traceback.format_exc(),
                )
                payload = error_response(
                    request_id, "plugin_error", str(error),
                )
            try:
                await write_frame(writer, payload, max_bytes=self.max_frame)
            except (TypeError, ValueError) as error:
                # 结果不可 JSON 化：降级成错误帧而不是断连。
                await write_frame(
                    writer,
                    error_response(
                        request_id, "plugin_error",
                        f"result is not JSON-serializable: {error}",
                    ),
                    max_bytes=self.max_frame,
                )
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError):  # pragma: no cover
                pass


def serve(app: Any, socket_path: str | Path | None = None) -> None:
    """模块级便捷入口（默认取 ``IPX_PLUGIN_SOCKET``）。"""
    path = socket_path or os.environ.get("IPX_PLUGIN_SOCKET", "")
    if not path:
        raise RuntimeError("no socket path: set IPX_PLUGIN_SOCKET")
    PluginServer(app, path).run()

"""最小插件 fixture：直接用 packages.plugin_spec.rpc 实现 v1 服务端。

作为 ProcessRuntime 的真实子进程被拉起，验证宿主↔插件的完整握手与调用链。
（WP9 的 SDK 是这层的正式封装，这里刻意不用它，避免测试自证。）
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.plugin_spec.rpc import (  # noqa: E402
    error_response,
    read_frame,
    response,
    write_frame,
)

SOCKET = os.environ.get("IPX_PLUGIN_SOCKET", "/tmp/ipx-plugin-fixture.sock")
KEY = os.environ.get("IPX_PLUGIN_KEY", "fixture.plugin")
VERSION = os.environ.get("IPX_PLUGIN_VERSION", "1.0.0")

STARTED_AT = time.time()

TOOLS = {
    "echo": {
        "name": "echo",
        "description": "return the arguments unchanged",
        "inputSchema": {
            "type": "object",
            "additionalProperties": True,
            "properties": {"value": {}},
        },
        "risk_level": 0,
        "side_effects": False,
    },
    "sleep": {
        "name": "sleep",
        "description": "sleep N seconds (for timeout tests)",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"seconds": {"type": "number"}},
            "required": ["seconds"],
        },
        "risk_level": 0,
        "side_effects": False,
    },
}


def _read_config() -> dict:
    path = os.environ.get("IPX_PLUGIN_CONFIG", "")
    if path and Path(path).exists():
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        frame = await read_frame(reader)
    except Exception:
        writer.close()
        return
    request_id = frame.get("id")
    method = frame.get("method")
    params = frame.get("params") or {}
    try:
        if method == "plugin.hello":
            result = {
                "key": KEY,
                "version": VERSION,
                "capabilities": [{"type": "tool", "id": f"{KEY}.echo"}],
            }
        elif method == "plugin.health":
            result = {
                "ready": True,
                "tools": sorted(TOOLS),
                "uptime_s": round(time.time() - STARTED_AT, 3),
            }
        elif method == "plugin.list_tools":
            result = {"tools": list(TOOLS.values())}
        elif method == "plugin.call_tool":
            result = _call_tool(params)
        elif method == "plugin.invoke_hook":
            result = _invoke_hook(params)
        elif method == "fixture.config":
            result = {"config": _read_config()}
        elif method == "fixture.env":
            result = {
                "has_secret_env": any(
                    k.endswith("_FILE") for k in os.environ
                ),
                "secret_files": sorted(
                    k for k in os.environ if k.endswith("_FILE")
                ),
                "values_in_env": [
                    k for k in os.environ
                    if k.startswith("IPX_SECRET_TEST") and not k.endswith("_FILE")
                ],
            }
        elif method == "fixture.exit":
            code = int(params.get("code", 0))
            writer.close()
            await writer.wait_closed()
            os._exit(code)
        else:
            raise ValueError(f"unknown method: {method}")
        await write_frame(writer, response(request_id, result))
    except Exception as error:
        await write_frame(
            writer, error_response(request_id, "plugin_error", str(error)),
        )
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (ConnectionError, OSError):
            pass


def _call_tool(params: dict) -> dict:
    tool = params.get("tool")
    arguments = params.get("arguments") or {}
    if tool == "echo":
        return {
            "result": {**arguments, "call_id": params.get("call_id")},
            "call_id": params.get("call_id"),
        }
    if tool == "sleep":
        seconds = float(arguments.get("seconds", 0))
        time.sleep(min(seconds, 30))
        return {"result": {"slept": seconds}, "call_id": params.get("call_id")}
    raise ValueError(f"unknown tool: {tool}")


def _invoke_hook(params: dict) -> dict:
    event = params.get("event")
    payload = params.get("payload") or {}
    # 成本护栏示例：预算超限即 deny。
    budget = _read_config().get("budget")
    if budget is not None and event == "tool.pre_invoke":
        estimated = float(payload.get("estimated_cost", 0) or 0)
        if estimated > float(budget):
            return {"effect": "deny", "message": "budget exceeded"}
    return {"effect": "allow"}


async def main() -> None:
    socket_path = Path(SOCKET)
    socket_path.parent.mkdir(parents=True, exist_ok=True)
    if socket_path.exists():
        socket_path.unlink()
    server = await asyncio.start_unix_server(handle, path=str(socket_path))
    try:
        async with server:
            await server.serve_forever()
    finally:
        if socket_path.exists():
            socket_path.unlink()


if __name__ == "__main__":
    asyncio.run(main())

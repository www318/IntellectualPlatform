"""PluginApp：插件作者面对的唯一入口（PLG-09）。

.. code-block:: python

    from packages.plugin_sdk import PluginApp

    app = PluginApp(key="acme.demo", name="Demo", version="1.0.0")

    @app.tool("echo", description="return arguments", side_effects=False)
    def echo(arguments: dict) -> dict:
        return dict(arguments)

    @app.hook("tool.pre_invoke", effect="deny", message="blocked")
    def guard(payload: dict):
        return payload.get("estimated_cost", 0) > 1.0   # True=拒绝, False=放行

    app.serve()   # Unix socket RPC 服务端（IPX_PLUGIN_SOCKET）

约束：只依赖 stdlib + ``packages.plugin_spec``（帧协议），插件进程不 import
services/*——宿主与插件之间只有 v1 RPC 协议这一个契约。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from .hooks import HookDef, evaluate

#: 宿主注入的环境变量（与 services/plugin_platform/runtime/process.py 对齐）。
ENV_SOCKET = "IPX_PLUGIN_SOCKET"
ENV_KEY = "IPX_PLUGIN_KEY"
ENV_VERSION = "IPX_PLUGIN_VERSION"
ENV_CONFIG = "IPX_PLUGIN_CONFIG"


@dataclass(slots=True)
class ToolDef:
    """一个已注册工具（handler 收到 JSON化的 arguments dict）。"""

    name: str
    handler: Callable[[dict[str, Any]], Any]
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    side_effects: bool = False
    risk_level: int = 0

    def to_descriptor(self) -> dict[str, Any]:
        """``plugin.list_tools`` 条目（与宿主目录同步字段对齐）。"""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": dict(self.input_schema),
            "risk_level": int(self.risk_level),
            "side_effects": bool(self.side_effects),
        }


#: 未声明 schema 时的默认：关闭式对象（清单层强制
#: ``additionalProperties=false``，见 plugin_spec 校验）。
DEFAULT_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {},
}


class PluginApp:
    """注册工具与 hook，生成清单，serve RPC。"""

    def __init__(
        self, *, key: str = "", name: str = "", version: str = "",
        plugin_type: str = "tool", runtime: str = "process",
        entrypoint: tuple[str, ...] | list[str] = ("python", "main.py"),
        description: str = "",
        permissions: tuple[str, ...] | list[str] = (),
        config_schema: Mapping[str, Any] | None = None,
        network: str = "none",
        allowed_hosts: tuple[str, ...] | list[str] = (),
        sandbox: Mapping[str, Any] | None = None,
    ) -> None:
        self.key = key or os.environ.get(ENV_KEY, "")
        self.name = name or self.key
        self.version = version or os.environ.get(ENV_VERSION, "0.1.0")
        self.plugin_type = plugin_type
        self.runtime = runtime
        self.entrypoint = tuple(entrypoint)
        self.description = description
        self.permissions = tuple(permissions)
        self.config_schema = dict(
            config_schema
            or {"type": "object", "additionalProperties": True}
        )
        self.network = network
        self.allowed_hosts = tuple(allowed_hosts)
        self.sandbox = dict(sandbox or {})
        self._tools: dict[str, ToolDef] = {}
        self._hooks: list[HookDef] = []
        self._started_at = time.time()

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------
    def tool(
        self, name: str | Callable[..., Any] | None = None, *,
        description: str = "",
        input_schema: Mapping[str, Any] | None = None,
        side_effects: bool = False, risk_level: int = 0,
    ):
        """``@app.tool(...)`` 或裸 ``@app.tool``；handler 收到 arguments dict。"""

        def register(function: Callable[[dict[str, Any]], Any],
                     tool_name: str) -> Callable[[dict[str, Any]], Any]:
            if tool_name in self._tools:
                raise ValueError(f"duplicate tool name: {tool_name!r}")
            self._tools[tool_name] = ToolDef(
                name=tool_name,
                handler=function,
                description=description or (function.__doc__ or "").strip().split("\n")[0],
                input_schema=dict(input_schema or DEFAULT_INPUT_SCHEMA),
                side_effects=side_effects,
                risk_level=risk_level,
            )
            return function

        if callable(name):                      # 裸 @app.tool
            return register(name, name.__name__)

        def decorator(function: Callable[[dict[str, Any]], Any]):
            return register(function, name or function.__name__)

        return decorator

    def hook(
        self, event: str = "tool.pre_invoke", *, effect: str = "observe",
        tool: str = "*", action: str = "",
        params: Mapping[str, Any] | None = None,
        message: str = "",
    ):
        """``@app.hook("tool.pre_invoke", effect="deny")`` 动态裁决 hook。

        装饰的函数是条件：``None/True`` → 静态 effect、``False`` → allow、
        ``str`` → 该 effect、``dict`` → ``{effect, message}``。带 handler 的
        hook 只经 ``plugin.invoke_hook`` 求值，不写进清单。
        """

        def decorator(function: Callable[[Mapping[str, Any]], Any]):
            self._hooks.append(HookDef(
                event=event, effect=effect, tool=tool, action=action,
                params=tuple((params or {}).items()),
                message=message or (function.__doc__ or "").strip().split("\n")[0],
                handler=function,
            ))
            return function

        return decorator

    def add_hook(
        self, event: str = "tool.pre_invoke", *, effect: str = "observe",
        tool: str = "*", action: str = "",
        params: Mapping[str, Any] | None = None, message: str = "",
    ) -> HookDef:
        """注册无条件声明式 hook（进清单，L1 直接消费）。"""
        hook = HookDef(
            event=event, effect=effect, tool=tool, action=action,
            params=tuple((params or {}).items()), message=message,
        )
        self._hooks.append(hook)
        return hook

    # ------------------------------------------------------------------
    # 运行时访问
    # ------------------------------------------------------------------
    @property
    def config(self) -> dict[str, Any]:
        """读宿主注入的 ``IPX_PLUGIN_CONFIG``（每次读盘，热更新可感知）。"""
        path = os.environ.get(ENV_CONFIG, "")
        if not path:
            return {}
        try:
            value = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def secret(self, name: str, default: str = "") -> str:
        """读 secret：``<NAME>_FILE`` 文件优先，其次环境变量。

        与宿主 ``<NAME>_FILE`` 注入约定一致；明文只在进程内出现。
        """
        path = os.environ.get(f"{name}_FILE", "")
        if path:
            try:
                value = Path(path).read_text(encoding="utf-8").strip()
            except OSError:
                value = ""
            if value:
                return value
        return os.environ.get(name, default)

    # ------------------------------------------------------------------
    # 清单
    # ------------------------------------------------------------------
    def manifest(self) -> dict[str, Any]:
        """生成与 ``ipx-plugin.json`` 同构的清单（WP1 校验层直接消费）。

        只序列化声明式 hook——带 handler 的动态裁决不进清单（见 hooks 模块）。
        """
        capabilities = [
            {
                "type": "tool",
                "id": f"{self.key}.{tool.name}",
                "description": tool.description,
                "inputSchema": dict(tool.input_schema),
                "side_effects": bool(tool.side_effects),
            }
            for tool in self._tools.values()
        ]
        payload: dict[str, Any] = {
            "key": self.key,
            "name": self.name,
            "version": self.version,
            "type": self.plugin_type,
            "runtime": self.runtime,
            "entrypoint": list(self.entrypoint),
            "description": self.description,
            "capabilities": capabilities,
            "permissions": list(self.permissions),
            "hooks": [
                hook.to_dict() for hook in self._hooks if hook.declarative
            ],
            "config_schema": dict(self.config_schema),
            "network": self.network,
        }
        if self.allowed_hosts:
            payload["allowed_hosts"] = list(self.allowed_hosts)
        if self.sandbox:
            payload["sandbox"] = dict(self.sandbox)
        return payload

    # ------------------------------------------------------------------
    # RPC 方法面（v1）
    # ------------------------------------------------------------------
    def handle(self, method: str, params: Mapping[str, Any]) -> Any:
        """按 v1 方法面分发；抛异常由服务端转成 error frame。"""
        params = dict(params or {})
        if method == "plugin.hello":
            return {
                "key": self.key,
                "version": self.version,
                "capabilities": [
                    {"type": "tool", "id": f"{self.key}.{tool.name}"}
                    for tool in self._tools.values()
                ],
            }
        if method == "plugin.health":
            return {
                "ready": True,
                "tools": sorted(self._tools),
                "uptime_s": round(time.time() - self._started_at, 3),
            }
        if method == "plugin.list_tools":
            return {
                "tools": [
                    tool.to_descriptor() for tool in self._tools.values()
                ],
            }
        if method == "plugin.call_tool":
            return self._call_tool(params)
        if method == "plugin.invoke_hook":
            return evaluate(
                self._hooks,
                event=str(params.get("event", "")),
                payload=params.get("payload") or {},
            )
        raise ValueError(f"unknown method: {method}")

    def _call_tool(self, params: Mapping[str, Any]) -> dict[str, Any]:
        name = str(params.get("tool", ""))
        tool = self._tools.get(name)
        if tool is None:
            raise ValueError(f"unknown tool: {name}")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")
        result = tool.handler(dict(arguments))
        return {"result": result, "call_id": params.get("call_id", "")}

    # ------------------------------------------------------------------
    # 服务端
    # ------------------------------------------------------------------
    def serve(
        self, socket_path: str | Path | None = None, *,
        install_signals: bool = True,
    ) -> None:
        """阻塞式启动 Unix socket RPC 服务端（SIGTERM/SIGINT 优雅退出）。"""
        from .server import PluginServer

        path = socket_path or os.environ.get(ENV_SOCKET, "")
        if not path:
            raise RuntimeError(
                f"no socket path: pass serve(socket_path) or set {ENV_SOCKET}",
            )
        server = PluginServer(self, path)
        server.run(install_signals=install_signals)


# 便于 ``from .app import tool`` 风格的默认实例由 __init__ 提供。

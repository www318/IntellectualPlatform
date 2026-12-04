"""IPX Python 插件 SDK：写插件只面对这一层。

.. code-block:: python

    from packages.plugin_sdk import tool, hook, serve

    @tool("echo", description="return arguments")
    def echo(arguments: dict) -> dict:
        return dict(arguments)

    serve()

模块级 ``tool``/``hook``/``serve`` 绑定默认 ``PluginApp``；需要显式控制时
用 ``PluginApp`` 实例（见 ``app.py``）。只依赖 stdlib + ``packages.plugin_spec``。
"""
from __future__ import annotations

import os

from .app import ENV_CONFIG, ENV_KEY, ENV_SOCKET, ENV_VERSION, PluginApp, ToolDef
from .hooks import EFFECTS, HOOK_EVENTS, HookDef, evaluate
from .server import PluginServer

#: 默认插件应用（进程级单例；key/version 取自宿主注入的环境变量）。
default_app = PluginApp()

#: 模块级便捷入口，绑定默认应用。
tool = default_app.tool
hook = default_app.hook
add_hook = default_app.add_hook


def serve(socket_path: str | None = None, *, install_signals: bool = True) -> None:
    """启动默认应用的 RPC 服务端（缺省 ``IPX_PLUGIN_SOCKET``）。"""
    path = socket_path or os.environ.get(ENV_SOCKET, "")
    if not path:
        raise RuntimeError(f"no socket path: set {ENV_SOCKET}")
    PluginServer(default_app, path).run(install_signals=install_signals)


def manifest() -> dict:
    """默认应用的清单（与 ipx-plugin.json 同构）。"""
    return default_app.manifest()


__all__ = [
    "EFFECTS",
    "ENV_CONFIG",
    "ENV_KEY",
    "ENV_SOCKET",
    "ENV_VERSION",
    "HOOK_EVENTS",
    "HookDef",
    "PluginApp",
    "PluginServer",
    "ToolDef",
    "add_hook",
    "default_app",
    "evaluate",
    "hook",
    "manifest",
    "serve",
    "tool",
]

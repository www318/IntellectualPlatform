"""IPX Plugin L1 声明式插件运行时：permissions + hook 执行器。

纯逻辑层，不读数据库。持久化加载在 services/plugin_runtime；本包不导出
仓储符号，避免把 DB 依赖带进 hook 执行路径。两个同名目录是分层，不是重复。
"""
from packages.plugin_runtime.engine import (
    HookDenial,
    HookObservation,
    HookOutcome,
    PluginRuntime,
)
from packages.plugin_runtime.manifest import (
    HOOK_EFFECTS,
    HOOK_EVENTS,
    HookSpec,
    PluginManifest,
    PluginPermissionError,
    PluginValidationError,
)

__all__ = [
    "HOOK_EFFECTS",
    "HOOK_EVENTS",
    "HookDenial",
    "HookObservation",
    "HookOutcome",
    "HookSpec",
    "PluginManifest",
    "PluginPermissionError",
    "PluginRuntime",
    "PluginValidationError",
]

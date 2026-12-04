"""Plugin L1 持久化：从 plugins 表加载声明式清单为运行时。

只做清单仓储与 fail-closed 校验；hook 执行器在 packages/plugin_runtime。
本模块单向依赖 packages，不可反向引用，也不要与本包合并。
"""
from services.plugin_runtime.repository import (
    list_enabled_manifests,
    load_runtime,
    manifest_from_row,
)

__all__ = [
    "list_enabled_manifests",
    "load_runtime",
    "manifest_from_row",
]

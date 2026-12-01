"""In-repo (builtin) Harness plugins.

Every plugin contributes capabilities to the kernel; the registry below is the
single source of truth for what this deployment can assemble and for the
``/api/harness/plugins`` catalogue. Tenant-declared plugins (L1) and external
process plugins (L3) are never registered in-process.
"""
from __future__ import annotations

from services.harness_kernel import PluginManifest, PluginRegistry
from services.harness_plugins import agent_native, agent_runtime, rag_knowledge

BUILTIN_MANIFESTS: tuple[PluginManifest, ...] = (
    agent_native.MANIFEST,
    agent_runtime.MANIFEST,
    rag_knowledge.MANIFEST,
)


def builtin_registry() -> PluginRegistry:
    """A fresh registry with every built-in plugin registered."""
    registry = PluginRegistry()
    for manifest in BUILTIN_MANIFESTS:
        registry.register(manifest)
    return registry


__all__ = [
    "BUILTIN_MANIFESTS",
    "agent_native",
    "agent_runtime",
    "builtin_registry",
    "rag_knowledge",
]

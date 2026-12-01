"""P0 tests for the in-memory plugin registry.

The registry is the fail-closed seam between "a plugin is declared" and "the
kernel may use it": unknown keys, non-builtin code and unprovided capabilities
must stop a run instead of degrading silently.
"""
from __future__ import annotations

import pytest

from services.harness_kernel.contracts import Capability, CapabilityType, PluginManifest
from services.harness_kernel.registry import (
    PluginRegistrationError,
    PluginRegistry,
    PluginResolutionError,
    manifest_from_mapping,
)


def _manifest(key: str, trust: str = "builtin", capabilities=()) -> PluginManifest:
    return PluginManifest(
        key=key,
        name=key,
        version="1.0.0",
        trust=trust,
        capabilities=tuple(Capability(capability, f"{key.split('.')[-1]}_cap") for capability in capabilities),
    )


def _registry() -> PluginRegistry:
    registry = PluginRegistry()
    registry.register(_manifest("ipx.agent.native", capabilities=("agent", "answer")))
    registry.register(_manifest("ipx.rag.knowledge", capabilities=("retriever", "answer", "tool")))
    registry.register(_manifest("ipx.model.openai", capabilities=("model",)))
    return registry


def test_resolve_returns_manifests_in_requested_order():
    registry = _registry()
    resolved = registry.resolve(
        ["ipx.rag.knowledge", "ipx.agent.native"],
        required=[CapabilityType.RETRIEVER, "agent"],
    )
    assert [item.key for item in resolved] == ["ipx.rag.knowledge", "ipx.agent.native"]


def test_resolve_deduplicates_keys():
    registry = _registry()
    resolved = registry.resolve(["ipx.rag.knowledge", "ipx.rag.knowledge"])
    assert len(resolved) == 1


def test_resolve_rejects_unknown_plugin():
    with pytest.raises(PluginResolutionError, match="unknown plugin"):
        _registry().resolve(["ipx.missing"])


def test_resolve_rejects_missing_capability():
    with pytest.raises(PluginResolutionError, match="retriever"):
        _registry().resolve(["ipx.agent.native"], required=["retriever"])


def test_resolve_rejects_unknown_capability_type():
    with pytest.raises(PluginResolutionError, match="unknown capability type"):
        _registry().resolve(["ipx.agent.native"], required=["quantum"])


def test_register_rejects_non_builtin_plugins():
    for trust in ("declarative", "subprocess"):
        with pytest.raises(PluginRegistrationError):
            PluginRegistry().register(_manifest("ipx.tenant.rule", trust=trust))


def test_register_rejects_duplicate_key():
    registry = PluginRegistry()
    registry.register(_manifest("ipx.agent.native", capabilities=("agent",)))
    with pytest.raises(PluginRegistrationError, match="duplicate"):
        registry.register(_manifest("ipx.agent.native", capabilities=("agent",)))


def test_capability_index_and_manifest_listing():
    index = _registry().capability_index()
    assert ("ipx.rag.knowledge", "knowledge_cap") in index["retriever"]
    assert ("ipx.model.openai", "openai_cap") in index["model"]
    assert [item.key for item in _registry().manifests()] == [
        "ipx.agent.native", "ipx.model.openai", "ipx.rag.knowledge",
    ]


def test_manifest_from_mapping_fails_closed():
    manifest = manifest_from_mapping({
        "key": "ipx.rag.knowledge", "name": "RAG", "version": "1.0.0",
        "trust": "builtin", "capabilities": [{"type": "retriever", "id": "knowledge"}],
    })
    assert manifest.capabilities[0].type is CapabilityType.RETRIEVER
    with pytest.raises(Exception):
        manifest_from_mapping({
            "key": "ipx.rag.knowledge", "name": "RAG", "version": "1.0.0",
            "trust": "builtin", "capabilities": ["retriever"],
        })

"""Dependency graph and layered profile resolution for the plugin registry."""
from __future__ import annotations

import pytest

from services.harness_kernel.contracts import (
    Capability,
    ContractError,
    LifecycleScope,
    PluginManifest,
    PluginTrust,
    Requirement,
)
from services.harness_kernel.profile import (
    PluginSelection,
    ProfileLayer,
    resolve_profile,
)
from services.harness_kernel.registry import (
    PluginRegistrationError,
    PluginRegistry,
    PluginResolutionError,
)


def _manifest(
    key: str,
    *,
    capabilities=(),
    requires=(),
    optional_requires=(),
    version: str = "1.0.0",
    compatibility: str = ">=1.0.0 <2.0.0",
    lifecycle_scope=LifecycleScope.APPLICATION,
) -> PluginManifest:
    return PluginManifest(
        key=key,
        name=key,
        version=version,
        trust=PluginTrust.BUILTIN,
        capabilities=tuple(
            Capability(capability_type, capability_id)
            for capability_type, capability_id in capabilities
        ),
        requires=tuple(requires),
        optional_requires=tuple(optional_requires),
        compatibility=compatibility,
        lifecycle_scope=lifecycle_scope,
    )


def _registry(*manifests: PluginManifest) -> PluginRegistry:
    registry = PluginRegistry()
    for manifest in manifests:
        registry.register(manifest)
    return registry


def test_requires_pulls_provider_in_before_dependant():
    registry = _registry(
        _manifest(
            "ipx.agent.native",
            capabilities=(("agent", "plan"),),
            requires=(Requirement("tool", "filesystem"),),
        ),
        _manifest(
            "ipx.tool.workspace",
            capabilities=(("tool", "filesystem"),),
        ),
    )
    resolved = registry.resolve(["ipx.agent.native"])
    assert [item.key for item in resolved] == ["ipx.tool.workspace", "ipx.agent.native"]


def test_missing_requirement_names_owner_and_capability():
    registry = _registry(
        _manifest(
            "ipx.agent.native",
            capabilities=(("agent", "plan"),),
            requires=("tool:filesystem",),
        ),
    )
    with pytest.raises(PluginResolutionError, match=r"ipx\.agent\.native -> requires tool:filesystem"):
        registry.resolve(["ipx.agent.native"])


def test_optional_requirement_is_used_only_when_present():
    consumer = _manifest(
        "ipx.agent.native",
        capabilities=(("agent", "plan"),),
        optional_requires=(Requirement("context", "facts"),),
    )
    without = _registry(consumer)
    assert [item.key for item in without.resolve(["ipx.agent.native"])] == [
        "ipx.agent.native",
    ]

    with_provider = _registry(
        consumer,
        _manifest("ipx.context.facts", capabilities=(("context", "facts"),)),
    )
    assert [item.key for item in with_provider.resolve(["ipx.agent.native"])] == [
        "ipx.context.facts",
        "ipx.agent.native",
    ]


def test_dependency_cycle_is_reported_with_chain():
    registry = _registry(
        _manifest("ipx.alpha", capabilities=(("tool", "alpha"),), requires=("tool:beta",)),
        _manifest("ipx.beta", capabilities=(("tool", "beta"),), requires=("tool:alpha",)),
    )
    with pytest.raises(PluginResolutionError, match="circular plugin dependency"):
        registry.resolve(["ipx.alpha"])


def test_requirement_version_range_is_enforced():
    registry = _registry(
        _manifest("ipx.agent.native", requires=(Requirement("tool", "filesystem", ">=2.0.0"),)),
        _manifest("ipx.tool.workspace", capabilities=(("tool", "filesystem"),), version="1.4.0"),
    )
    with pytest.raises(PluginResolutionError, match=r"requires tool:filesystem >=2.0.0"):
        registry.resolve(["ipx.agent.native"])


def test_incompatible_kernel_version_is_rejected_at_resolution():
    registry = _registry(
        _manifest("ipx.agent.native", compatibility=">=2.0.0 <3.0.0"),
    )
    with pytest.raises(PluginResolutionError, match="requires kernel"):
        registry.resolve(["ipx.agent.native"])


def test_duplicate_capability_provider_is_rejected_at_registration():
    registry = _registry(_manifest("ipx.tool.one", capabilities=(("tool", "filesystem"),)))
    with pytest.raises(PluginRegistrationError, match="already provided by ipx.tool.one"):
        registry.register(_manifest("ipx.tool.two", capabilities=(("tool", "filesystem"),)))


def test_required_accepts_type_and_type_id_specs():
    registry = _registry(
        _manifest(
            "ipx.rag.knowledge",
            capabilities=(("retriever", "knowledge"),),
        ),
    )
    assert registry.resolve(["ipx.rag.knowledge"], required=["retriever:knowledge"])
    with pytest.raises(PluginResolutionError, match="retriever:other"):
        registry.resolve(["ipx.rag.knowledge"], required=["retriever:other"])


def test_manifest_parses_new_fields_and_rejects_overlap():
    manifest = PluginManifest.from_dict({
        "key": "ipx.agent.native", "name": "Native", "version": "1.0.0",
        "trust": "builtin",
        "capabilities": [{"type": "agent", "id": "plan"}],
        "requires": ["tool:filesystem"],
        "optional_requires": [{"type": "context", "id": "facts", "version": ">=1.0.0"}],
        "compatibility": "^1.0.0",
        "lifecycle_scope": "run",
    })
    assert manifest.requires[0].type.value == "tool"
    assert manifest.optional_requires[0].version == ">=1.0.0"
    assert manifest.lifecycle_scope is LifecycleScope.RUN
    assert manifest.to_dict()["lifecycle_scope"] == "run"

    with pytest.raises(ContractError, match="both required and optional"):
        PluginManifest.from_dict({
            "key": "ipx.agent.native", "name": "Native", "version": "1.0.0",
            "trust": "builtin",
            "capabilities": [{"type": "agent", "id": "plan"}],
            "requires": ["tool:filesystem"],
            "optional_requires": ["tool:filesystem"],
        })


def test_profile_layers_override_config_and_track_origin():
    registry = _registry(
        _manifest("ipx.agent.native", capabilities=(("agent", "plan"),)),
        _manifest("ipx.rag.knowledge", capabilities=(("retriever", "knowledge"),)),
    )
    layers = [
        ProfileLayer("ipx.default", (
            PluginSelection("ipx.agent.native", config={"max_steps": 4}),
        )),
        ProfileLayer("workspace", (
            PluginSelection("ipx.agent.native", config={"max_steps": 8}),
            PluginSelection("ipx.rag.knowledge", config={"top_k": 5}),
        )),
    ]
    resolved = resolve_profile(layers, registry)
    assert resolved.plugins == ("ipx.agent.native", "ipx.rag.knowledge")
    assert resolved.configs["ipx.agent.native"] == {"max_steps": 8}
    assert resolved.origins["ipx.agent.native"]["max_steps"] == "workspace"
    assert resolved.origins["ipx.rag.knowledge"]["top_k"] == "workspace"


def test_profile_layer_can_disable_and_profile_cannot_carry_code():
    registry = _registry(_manifest("ipx.agent.native", capabilities=(("agent", "plan"),)))
    resolved = resolve_profile(
        [
            ProfileLayer("ipx.default", (PluginSelection("ipx.agent.native"),)),
            ProfileLayer("user", (PluginSelection("ipx.agent.native", enabled=False),)),
        ],
        registry,
    )
    assert resolved.plugins == ()

    with pytest.raises(ContractError, match="profiles cannot carry code"):
        PluginSelection.from_dict({"key": "ipx.agent.native", "entrypoint": "pkg.mod"})


def test_profile_digest_is_stable_and_dependency_order_is_deterministic():
    registry = _registry(
        _manifest(
            "ipx.agent.native",
            capabilities=(("agent", "plan"),),
            requires=(Requirement("retriever", "knowledge"),),
        ),
        _manifest("ipx.rag.knowledge", capabilities=(("retriever", "knowledge"),)),
    )
    layer = ProfileLayer("ipx.default", (
        PluginSelection("ipx.agent.native", config={"max_steps": 4}),
    ))
    first = resolve_profile([layer], registry)
    second = resolve_profile([layer], registry)
    assert first.plugins == ("ipx.rag.knowledge", "ipx.agent.native")
    assert first.configs["ipx.rag.knowledge"] == {}
    assert first.origins["ipx.rag.knowledge"] == {}
    assert first.digest == second.digest

    changed = resolve_profile(
        [ProfileLayer("ipx.default", (
            PluginSelection("ipx.agent.native", config={"max_steps": 5}),
        ))],
        registry,
    )
    assert changed.digest != first.digest

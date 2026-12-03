"""In-memory plugin registry: manifest validation and capability negotiation.

The registry is still deliberately small and in-process: only in-repo
(``builtin``) plugins may be registered, unknown keys fail closed, and a run
that requires a capability nobody provides is rejected instead of silently
degrading.

Resolution is a deterministic dependency graph walk: a plugin's ``requires``
entries pull in the plugin that provides the capability, ``optional_requires``
are used when a provider is registered, dependencies come before dependants and
cycles are reported with the full chain. Manifests outside the registry's
kernel API compatibility range are rejected before anything starts.

Tenant plugins stay declarative (L1) and subprocess plugins (L3) are described
by manifests but never loaded in-process.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping

from .contracts import (
    Capability,
    CapabilityType,
    ContractError,
    PluginManifest,
    PluginTrust,
    Requirement,
)
from .versioning import satisfies

KERNEL_API_VERSION = "1.0.0"


class PluginRegistrationError(ContractError):
    """The registry refuses a plugin declaration."""


class PluginResolutionError(LookupError):
    """A run references an unknown plugin, dependency or capability."""


@dataclass(slots=True)
class PluginRegistry:
    kernel_api_version: str = KERNEL_API_VERSION
    _plugins: dict[str, PluginManifest] = field(default_factory=dict)
    # (capability type, capability id) -> plugin key
    _providers: dict[tuple[str, str], str] = field(default_factory=dict)

    def register(self, manifest: PluginManifest) -> None:
        if not isinstance(manifest, PluginManifest):
            raise PluginRegistrationError("register() expects a PluginManifest")
        if manifest.trust is not PluginTrust.BUILTIN:
            # Tenant-declared and subprocess plugins must never execute inside
            # the kernel process; registration is reserved for in-repo code.
            raise PluginRegistrationError(
                f"only builtin plugins can be registered in-process: {manifest.key}"
            )
        if manifest.key in self._plugins:
            raise PluginRegistrationError(f"duplicate plugin key: {manifest.key}")
        for capability in manifest.capabilities:
            pair = (capability.type.value, capability.id)
            existing = self._providers.get(pair)
            if existing is not None:
                raise PluginRegistrationError(
                    f"capability {pair[0]}:{pair[1]} is already provided by {existing}"
                )
        self._plugins[manifest.key] = manifest
        for capability in manifest.capabilities:
            self._providers[(capability.type.value, capability.id)] = manifest.key

    def resolve(
        self,
        keys: Iterable[str],
        required: Iterable[str | CapabilityType] = (),
    ) -> tuple[PluginManifest, ...]:
        """Return manifests for ``keys`` plus their dependencies, in run order.

        ``required`` accepts a capability type (``"retriever"``) or a
        ``"type:id"`` pair (``"retriever:knowledge"``) and is asserted against
        the resolved set.
        """
        seeds: list[str] = []
        selected: dict[str, PluginManifest] = {}
        for key in keys:
            if key in selected:
                continue
            manifest = self._plugins.get(key)
            if manifest is None:
                raise PluginResolutionError(f"unknown plugin: {key}")
            selected[key] = manifest
            seeds.append(key)

        self._expand_dependencies(seeds, selected)
        for manifest in selected.values():
            self._assert_kernel_compatible(manifest)

        ordered = self._topological_order(seeds, selected)
        self._assert_required(ordered, required)
        return tuple(selected[key] for key in ordered)

    def capability_index(self) -> dict[str, tuple[tuple[str, str], ...]]:
        """Map capability type to ``(plugin_key, capability_id)`` pairs."""
        index: dict[str, list[tuple[str, str]]] = {}
        for key, manifest in self._plugins.items():
            for capability in manifest.capabilities:
                index.setdefault(capability.type.value, []).append((key, capability.id))
        return {name: tuple(items) for name, items in index.items()}

    def manifests(self) -> tuple[PluginManifest, ...]:
        return tuple(self._plugins[key] for key in sorted(self._plugins))

    def provider_of(self, capability_type: str, capability_id: str) -> str | None:
        return self._providers.get((_type_value(capability_type), capability_id))

    def manifest(self, key: str) -> PluginManifest | None:
        return self._plugins.get(key)

    def _expand_dependencies(
        self, seeds: list[str], selected: dict[str, PluginManifest],
    ) -> None:
        index = 0
        while index < len(seeds):
            manifest = selected[seeds[index]]
            index += 1
            for requirement in manifest.requires:
                provider = self._provider_for(requirement, manifest.key, optional=False)
                if provider not in selected:
                    selected[provider] = self._plugins[provider]
                    seeds.append(provider)
            for requirement in manifest.optional_requires:
                provider = self._provider_for(requirement, manifest.key, optional=True)
                if provider is not None and provider not in selected:
                    selected[provider] = self._plugins[provider]
                    seeds.append(provider)

    def _provider_for(
        self, requirement: Requirement, owner: str, *, optional: bool,
    ) -> str | None:
        pair = (requirement.type.value, requirement.id)
        provider = self._providers.get(pair)
        if provider is None:
            if optional:
                return None
            raise PluginResolutionError(
                f"{owner} -> requires {pair[0]}:{pair[1]}, "
                "but no registered plugin provides it"
            )
        provided = self._plugins[provider]
        if requirement.version and not satisfies(provided.version, requirement.version):
            raise PluginResolutionError(
                f"{owner} -> requires {pair[0]}:{pair[1]} {requirement.version}, "
                f"but {provider} is {provided.version}"
            )
        return provider

    def _assert_kernel_compatible(self, manifest: PluginManifest) -> None:
        if not satisfies(self.kernel_api_version, manifest.compatibility):
            raise PluginResolutionError(
                f"{manifest.key} requires kernel {manifest.compatibility}, "
                f"registry is {self.kernel_api_version}"
            )

    def _topological_order(
        self, seeds: list[str], selected: dict[str, PluginManifest],
    ) -> list[str]:
        order: list[str] = []
        state: dict[str, int] = {}

        def visit(key: str, chain: list[str]) -> None:
            status = state.get(key, 0)
            if status == 2:
                return
            if status == 1:
                cycle = chain[chain.index(key):] if key in chain else chain
                raise PluginResolutionError(
                    "circular plugin dependency: " + " -> ".join([*cycle, key])
                )
            state[key] = 1
            for dependency in self._dependencies_of(selected[key], selected):
                visit(dependency, [*chain, key])
            state[key] = 2
            order.append(key)

        for seed in seeds:
            visit(seed, [])
        return order

    def _dependencies_of(
        self, manifest: PluginManifest, selected: Mapping[str, PluginManifest],
    ) -> tuple[str, ...]:
        dependencies: list[str] = []
        for requirement in (*manifest.requires, *manifest.optional_requires):
            provider = self._providers.get((requirement.type.value, requirement.id))
            if provider is not None and provider in selected:
                dependencies.append(provider)
        return tuple(dependencies)

    def _assert_required(
        self,
        ordered: Iterable[str],
        required: Iterable[str | CapabilityType],
    ) -> None:
        manifests = [self._plugins[key] for key in ordered]
        missing: list[str] = []
        for item in required:
            capability_type, capability_id = _capability_spec(item)
            found = any(
                capability.type.value == capability_type
                and (capability_id is None or capability.id == capability_id)
                for manifest in manifests
                for capability in manifest.capabilities
            )
            if not found:
                missing.append(
                    capability_type if capability_id is None
                    else f"{capability_type}:{capability_id}"
                )
        if missing:
            raise PluginResolutionError(
                "missing required capabilities: " + ", ".join(sorted(set(missing)))
            )


def _type_value(value: str | CapabilityType) -> str:
    if isinstance(value, CapabilityType):
        return value.value
    try:
        return CapabilityType(value).value
    except ValueError as error:
        raise PluginResolutionError(f"unknown capability type: {value!r}") from error


def _capability_spec(item: str | CapabilityType) -> tuple[str, str | None]:
    if isinstance(item, CapabilityType):
        return item.value, None
    capability_type, separator, capability_id = item.partition(":")
    value = _type_value(capability_type)
    return value, (capability_id if separator else None)


def manifest_from_mapping(payload: Mapping[str, object]) -> PluginManifest:
    """Load a manifest from JSON/DB without trusting its shape."""
    manifest = PluginManifest.from_dict(payload)
    # from_dict already validates; this return keeps a single call site for
    # callers that only have a mapping.
    return manifest


def capabilities_of(manifests: Iterable[PluginManifest]) -> tuple[Capability, ...]:
    return tuple(
        capability
        for manifest in manifests
        for capability in manifest.capabilities
    )

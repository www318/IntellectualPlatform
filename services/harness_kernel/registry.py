"""In-memory plugin registry: manifest validation and capability negotiation.

P0 keeps this deliberately small and static: only in-repo (``builtin``)
plugins may be registered, unknown keys fail closed, and a run that requires a
capability nobody provides is rejected instead of silently degrading.

Tenant plugins stay declarative (L1) and subprocess plugins (L3) are described
by manifests but never loaded in-process; both arrive in later phases.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping

from .contracts import Capability, CapabilityType, ContractError, PluginManifest, PluginTrust


class PluginRegistrationError(ContractError):
    """The registry refuses a plugin declaration."""


class PluginResolutionError(LookupError):
    """A run references an unknown plugin or an unprovided capability."""


@dataclass(slots=True)
class PluginRegistry:
    _plugins: dict[str, PluginManifest] = field(default_factory=dict)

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
        self._plugins[manifest.key] = manifest

    def resolve(
        self,
        keys: Iterable[str],
        required: Iterable[str | CapabilityType] = (),
    ) -> tuple[PluginManifest, ...]:
        """Return the manifests for ``keys`` and assert required capabilities."""
        resolved: list[PluginManifest] = []
        seen: set[str] = set()
        for key in keys:
            if key in seen:
                continue
            manifest = self._plugins.get(key)
            if manifest is None:
                raise PluginResolutionError(f"unknown plugin: {key}")
            seen.add(key)
            resolved.append(manifest)
        missing = sorted(
            {
                self._capability_value(item)
                for item in required
                if not any(
                    capability.type.value == self._capability_value(item)
                    for manifest in resolved
                    for capability in manifest.capabilities
                )
            }
        )
        if missing:
            raise PluginResolutionError(
                "missing required capabilities: " + ", ".join(missing)
            )
        return tuple(resolved)

    def capability_index(self) -> dict[str, tuple[tuple[str, str], ...]]:
        """Map capability type to ``(plugin_key, capability_id)`` pairs."""
        index: dict[str, list[tuple[str, str]]] = {}
        for key, manifest in self._plugins.items():
            for capability in manifest.capabilities:
                index.setdefault(capability.type.value, []).append((key, capability.id))
        return {name: tuple(items) for name, items in index.items()}

    def manifests(self) -> tuple[PluginManifest, ...]:
        return tuple(self._plugins[key] for key in sorted(self._plugins))

    @staticmethod
    def _capability_value(value: str | CapabilityType) -> str:
        if isinstance(value, CapabilityType):
            return value.value
        try:
            return CapabilityType(value).value
        except ValueError as error:
            raise PluginResolutionError(
                f"unknown capability type: {value!r}"
            ) from error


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

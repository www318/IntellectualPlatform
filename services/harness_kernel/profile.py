"""Harness Profile: layered plugin selection resolved into a run snapshot.

A profile only names plugins and their configuration. It never carries an
entrypoint, module path or command: in-process code is bound by the registry's
builtin whitelist, so a tenant or workspace layer cannot turn assembly into
arbitrary code execution.

Layers are applied in order (IPX default -> workspace/project -> user choice);
later layers override individual config keys, and ``enabled: false`` removes a
plugin selected by an earlier layer. Resolution then runs through
:class:`PluginRegistry`, so the final order is dependency-correct and stable,
and the digest captures exactly what a run was assembled from.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .contracts import CapabilityType, ContractError, PluginManifest, _ident
from .registry import PluginRegistry

# Keys that would turn a profile into a code-loading manifest.
_CODE_KEYS = frozenset({"entrypoint", "module", "import", "command", "script", "executable"})


@dataclass(frozen=True, slots=True)
class PluginSelection:
    """One plugin named by a profile layer."""

    key: str
    enabled: bool = True
    config: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", _ident(self.key, "plugin key"))
        if not isinstance(self.enabled, bool):
            raise ContractError("enabled must be a boolean")
        if not isinstance(self.config, Mapping):
            raise ContractError("plugin config must be a mapping")
        object.__setattr__(self, "config", dict(self.config))

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PluginSelection":
        if not isinstance(payload, Mapping):
            raise ContractError("plugin selection must be a mapping")
        rejected = _CODE_KEYS.intersection(payload)
        if rejected:
            raise ContractError(
                "profiles cannot carry code: " + ", ".join(sorted(rejected))
            )
        return cls(
            key=payload.get("key", ""),
            enabled=payload.get("enabled", True),
            config=payload.get("config") or {},
        )

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "enabled": self.enabled, "config": dict(self.config)}


@dataclass(frozen=True, slots=True)
class ProfileLayer:
    """One ordered configuration source, e.g. ``ipx.default`` or ``workspace``."""

    key: str
    plugins: Sequence[PluginSelection] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", _ident(self.key, "profile layer key"))
        selections = tuple(self.plugins)
        if any(not isinstance(item, PluginSelection) for item in selections):
            raise ContractError("layer plugins must be PluginSelection values")
        object.__setattr__(self, "plugins", selections)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProfileLayer":
        if not isinstance(payload, Mapping):
            raise ContractError("profile layer must be a mapping")
        plugins = payload.get("plugins") or []
        if not isinstance(plugins, Sequence) or isinstance(plugins, (str, bytes)):
            raise ContractError("layer plugins must be a list")
        return cls(
            key=payload.get("key", ""),
            plugins=tuple(PluginSelection.from_dict(item) for item in plugins),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "plugins": [item.to_dict() for item in self.plugins]}


@dataclass(frozen=True, slots=True)
class ResolvedProfile:
    """The deterministic result of applying layers and resolving dependencies."""

    layers: tuple[str, ...]
    plugins: tuple[str, ...]
    configs: Mapping[str, Mapping[str, Any]]
    origins: Mapping[str, Mapping[str, str]]
    versions: Mapping[str, str]
    kernel_api_version: str
    digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "layers": list(self.layers),
            "plugins": list(self.plugins),
            "configs": {key: dict(value) for key, value in self.configs.items()},
            "origins": {key: dict(value) for key, value in self.origins.items()},
            "versions": dict(self.versions),
            "kernel_api_version": self.kernel_api_version,
            "digest": self.digest,
        }


def resolve_profile(
    layers: Iterable[ProfileLayer],
    registry: PluginRegistry,
    required: Iterable[str | CapabilityType] = (),
) -> ResolvedProfile:
    """Merge ``layers``, resolve dependencies and freeze the run snapshot."""
    layer_list = tuple(layers)
    merged: dict[str, PluginSelection] = {}
    origins: dict[str, dict[str, str]] = {}

    for layer in layer_list:
        for selection in layer.plugins:
            if not selection.enabled:
                merged.pop(selection.key, None)
                origins.pop(selection.key, None)
                continue
            previous = merged.get(selection.key)
            config = dict(previous.config) if previous else {}
            config.update(selection.config)
            merged[selection.key] = PluginSelection(
                key=selection.key, enabled=True, config=config,
            )
            for config_key in selection.config:
                origins.setdefault(selection.key, {})[config_key] = layer.key

    manifests = registry.resolve(merged.keys(), required)
    plugins = tuple(manifest.key for manifest in manifests)
    configs = {
        key: dict(merged[key].config) if key in merged else {} for key in plugins
    }
    origin_map = {
        key: dict(origins.get(key, {})) for key in plugins
    }
    versions = {manifest.key: manifest.version for manifest in manifests}
    digest = _digest(registry.kernel_api_version, manifests, configs)
    return ResolvedProfile(
        layers=tuple(layer.key for layer in layer_list),
        plugins=plugins,
        configs=configs,
        origins=origin_map,
        versions=versions,
        kernel_api_version=registry.kernel_api_version,
        digest=digest,
    )


def _digest(
    kernel_api_version: str,
    manifests: Sequence[PluginManifest],
    configs: Mapping[str, Mapping[str, Any]],
) -> str:
    payload = {
        "kernel_api_version": kernel_api_version,
        "plugins": [
            {
                "key": manifest.key,
                "version": manifest.version,
                "config": dict(configs[manifest.key]),
            }
            for manifest in manifests
        ],
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

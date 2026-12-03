"""Read-only diagnostics: explain a profile, validate manifests, render docs.

Everything here is generated from the kernel's own contracts, so the answers
cannot drift from the runtime: plugin order and capability providers come from
:class:`PluginRegistry`, config origins from :func:`resolve_profile`, extension
points from :data:`EXTENSION_POINTS`, ports from :mod:`ports`.

``inspect_harness`` answers "where did this plugin come from, why is it on,
what does it provide, what does it need, and which layer set each config key".
``validate_manifest`` performs the static checks (contract shape, unknown or
code-bearing fields, kernel compatibility, capability conflicts and
requirement resolution) without importing or executing plugin code.
"""
from __future__ import annotations

import dataclasses
import inspect as _inspect
from typing import Any, Iterable, Mapping, Sequence

from .contracts import ContractError, PluginManifest
from .hooks import EXTENSION_POINTS
from .profile import ProfileLayer, resolve_profile
from .registry import KERNEL_API_VERSION, PluginRegistry
from .versioning import satisfies

MANIFEST_FIELDS = frozenset(
    field.name for field in dataclasses.fields(PluginManifest)
)
_CODE_FIELDS = frozenset({"entrypoint", "module", "import", "command", "script", "executable"})


def parse_profile(payload: Any) -> tuple[ProfileLayer, ...]:
    """Accept ``{"layers": [...]}``, a list of layers, or one layer object."""
    if isinstance(payload, Mapping) and "layers" in payload:
        layers = payload["layers"]
        if not isinstance(layers, Sequence) or isinstance(layers, (str, bytes)):
            raise ContractError("profile layers must be a list")
        return tuple(ProfileLayer.from_dict(item) for item in layers)
    if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes, Mapping)):
        return tuple(ProfileLayer.from_dict(item) for item in payload)
    return (ProfileLayer.from_dict(payload),)


def inspect_harness(
    layers: Iterable[ProfileLayer],
    registry: PluginRegistry,
    required: Iterable[Any] = (),
) -> dict[str, Any]:
    """Explain the resolved assembly of ``layers`` as JSON-ready data."""
    layer_list = tuple(layers)
    resolved = resolve_profile(layer_list, registry, required)
    manifests = registry.resolve(resolved.plugins, required)

    selected_by: dict[str, list[str]] = {}
    for layer in layer_list:
        for selection in layer.plugins:
            if selection.enabled:
                selected_by.setdefault(selection.key, []).append(layer.key)

    required_by: dict[str, list[str]] = {}
    requirement_views: dict[str, list[dict[str, Any]]] = {}
    optional_views: dict[str, list[dict[str, Any]]] = {}
    for manifest in manifests:
        requirement_views[manifest.key] = [
            _requirement_view(registry, manifest.key, requirement, optional=False)
            for requirement in manifest.requires
        ]
        optional_views[manifest.key] = [
            _requirement_view(registry, manifest.key, requirement, optional=True)
            for requirement in manifest.optional_requires
        ]
        for requirement in (*manifest.requires, *manifest.optional_requires):
            provider = registry.provider_of(requirement.type.value, requirement.id)
            if provider is not None:
                required_by.setdefault(provider, []).append(manifest.key)

    plugins = []
    for order, manifest in enumerate(manifests):
        selected = selected_by.get(manifest.key, [])
        plugins.append({
            "order": order,
            "key": manifest.key,
            "name": manifest.name,
            "version": manifest.version,
            "trust": manifest.trust.value,
            "lifecycle_scope": manifest.lifecycle_scope.value,
            "reason": "selected" if selected else "dependency",
            "selected_by": list(selected),
            "required_by": sorted(set(required_by.get(manifest.key, []))),
            "capabilities": [capability.to_dict() for capability in manifest.capabilities],
            "requires": requirement_views[manifest.key],
            "optional_requires": optional_views[manifest.key],
            "config": dict(resolved.configs.get(manifest.key, {})),
            "config_origins": dict(resolved.origins.get(manifest.key, {})),
        })

    return {
        "layers": list(resolved.layers),
        "kernel_api_version": resolved.kernel_api_version,
        "digest": resolved.digest,
        "plugins": plugins,
    }


def validate_manifest(
    payload: Any,
    registry: PluginRegistry | None = None,
) -> dict[str, Any]:
    """Statically validate a manifest mapping; never imports plugin code."""
    problems: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    kernel = registry.kernel_api_version if registry is not None else KERNEL_API_VERSION

    if not isinstance(payload, Mapping):
        return _report(None, kernel, [("invalid_contract", "", "manifest must be a mapping")], [])

    for field in payload:
        if field in MANIFEST_FIELDS:
            continue
        if field in _CODE_FIELDS:
            problems.append((
                "entrypoint_not_allowed", field,
                "manifests may not carry code; builtin entrypoints are bound by the registry",
            ))
        else:
            problems.append(("unknown_field", field, f"unknown manifest field: {field}"))

    try:
        manifest = PluginManifest.from_dict(payload)
    except ContractError as error:
        problems.append(("invalid_contract", "", str(error)))
        return _report(None, kernel, problems, warnings)

    if not satisfies(kernel, manifest.compatibility):
        problems.append((
            "incompatible_kernel", "compatibility",
            f"requires kernel {manifest.compatibility}, current is {kernel}",
        ))

    if registry is not None:
        for capability in manifest.capabilities:
            provider = registry.provider_of(capability.type.value, capability.id)
            if provider is not None and provider != manifest.key:
                problems.append((
                    "capability_conflict", f"capabilities.{capability.type.value}",
                    f"{capability.type.value}:{capability.id} is already provided by {provider}",
                ))
        for requirement in manifest.requires:
            entry = _requirement_view(registry, manifest.key, requirement, optional=False)
            if entry["status"] != "satisfied":
                problems.append((
                    "unresolved_requirement", f"requires.{requirement.type.value}",
                    entry["message"],
                ))
        for requirement in manifest.optional_requires:
            entry = _requirement_view(registry, manifest.key, requirement, optional=True)
            if entry["status"] == "missing":
                warnings.append((
                    "optional_requirement_missing", f"optional_requires.{requirement.type.value}",
                    entry["message"],
                ))
            elif entry["status"] == "incompatible":
                problems.append((
                    "incompatible_requirement", f"optional_requires.{requirement.type.value}",
                    entry["message"],
                ))

    return _report(manifest, kernel, problems, warnings)


def render_docs(registry: PluginRegistry | None = None) -> str:
    """Generate the harness reference from contracts, ports and the registry."""
    lines: list[str] = ["# IPX Harness 参考（由代码契约生成）", ""]
    lines += ["## 扩展点", "", "| 扩展点 | 版本 | 允许 kind | 默认超时 | 错误策略 | 审计事件 |",
              "| --- | --- | --- | --- | --- | --- |"]
    for spec in EXTENSION_POINTS.values():
        kinds = " / ".join(sorted(kind.value for kind in spec.kinds))
        lines.append(
            f"| `{spec.point.value}` | {spec.version} | {kinds} | {spec.timeout_ms}ms "
            f"| {spec.error_policy} | `{spec.audit_event}` |"
        )

    lines += ["", "## Manifest 字段", "", "| 字段 | 类型 |", "| --- | --- |"]
    for field in dataclasses.fields(PluginManifest):
        lines.append(f"| `{field.name}` | `{_type_name(field.type)}` |")

    lines += ["", "## 示例插件", "", "```json", _TEMPLATE_MANIFEST.strip(), "```", ""]

    lines += ["## Ports", ""]
    from . import ports as ports_module

    for name, port in _inspect.getmembers(ports_module, _inspect.isclass):
        if port.__module__ != ports_module.__name__:
            continue
        lines.append(f"### {name}")
        lines.append("")
        doc = (_inspect.getdoc(port) or "").split("\n")[0]
        if doc:
            lines += [doc, ""]
        for method_name, method in _inspect.getmembers(port, _inspect.isfunction):
            lines.append(f"- `{method_name}{_inspect.signature(method)}`")
        lines.append("")

    if registry is not None:
        lines += ["## 已注册插件", "", "| 插件 | 版本 | 信任 | 作用域 | 能力 | 依赖 |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for manifest in registry.manifests():
            capabilities = ", ".join(
                f"{item.type.value}:{item.id}" for item in manifest.capabilities
            ) or "-"
            requires = ", ".join(
                f"{item.type.value}:{item.id}" for item in manifest.requires
            ) or "-"
            lines.append(
                f"| `{manifest.key}` | {manifest.version} | {manifest.trust.value} "
                f"| {manifest.lifecycle_scope.value} | {capabilities} | {requires} |"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


_TEMPLATE_MANIFEST = """
{
  "key": "ipx.example.hello",
  "name": "Hello Plugin",
  "version": "1.0.0",
  "trust": "builtin",
  "lifecycle_scope": "application",
  "capabilities": [{"type": "tool", "id": "hello"}],
  "requires": ["tool:filesystem"],
  "compatibility": ">=1.0.0 <2.0.0",
  "config_schema": {"type": "object", "properties": {}},
  "permissions": ["tool:execute"]
}
"""


def _requirement_view(
    registry: PluginRegistry,
    owner: str,
    requirement: Any,
    *,
    optional: bool,
) -> dict[str, Any]:
    """Describe one requirement and whether the registry satisfies it."""
    pair = f"{requirement.type.value}:{requirement.id}"
    provider = registry.provider_of(requirement.type.value, requirement.id)
    if provider is None:
        verb = "may require" if optional else "requires"
        return {
            "requirement": pair,
            "version": requirement.version,
            "provider": None,
            "status": "missing",
            "message": f"{owner} -> {verb} {pair}, but no registered plugin provides it",
        }
    provided = registry.manifest(provider)
    if provided is None:  # registry is internally inconsistent
        raise ContractError(f"provider {provider} is not registered")
    if requirement.version and not satisfies(provided.version, requirement.version):
        return {
            "requirement": pair,
            "version": requirement.version,
            "provider": provider,
            "status": "incompatible",
            "message": (
                f"{owner} -> requires {pair} {requirement.version}, "
                f"but {provider} is {provided.version}"
            ),
        }
    return {
        "requirement": pair,
        "version": requirement.version,
        "provider": provider,
        "status": "satisfied",
        "message": f"{owner} -> {pair} provided by {provider}",
    }


def _report(
    manifest: PluginManifest | None,
    kernel: str,
    problems: Sequence[tuple[str, str, str]],
    warnings: Sequence[tuple[str, str, str]],
) -> dict[str, Any]:
    return {
        "valid": not problems,
        "key": manifest.key if manifest is not None else None,
        "version": manifest.version if manifest is not None else None,
        "kernel_api_version": kernel,
        "problems": [
            {"code": code, "field": field, "message": message}
            for code, field, message in problems
        ],
        "warnings": [
            {"code": code, "field": field, "message": message}
            for code, field, message in warnings
        ],
    }


def _type_name(value: Any) -> str:
    text = getattr(value, "__name__", None) or str(value)
    return text.replace("typing.", "")

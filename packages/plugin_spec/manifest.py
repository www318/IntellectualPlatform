"""IPX 插件包清单（``ipx-plugin.json``）与校验。

插件包是可被安装、隔离运行的交付单元，清单是它的唯一声明入口。设计上：

* 结构校验交给 JSON Schema（``schema/ipx-plugin.schema.json``），
  语义校验（权限绑定、hook 语义、资源边界）在这里逐条执行；
* 所有错误聚合后一次性抛出，注册方能看到全部问题而不是逐个试错；
* 本模块只依赖标准库、``jsonschema`` 与 ``packages.plugin_runtime``，
  不 import ``services.*``——SDK 侧（WP9）必须能在插件进程里独立使用它。

清单是声明而非授权：``permissions`` 只表达诉求，授予由管理员审批（WP8）。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence

from packages.plugin_runtime.manifest import HookSpec, PluginManifest as L1Manifest

try:  # pragma: no cover - jsonschema is a declared dependency
    from jsonschema import Draft202012Validator
except ImportError:  # pragma: no cover
    Draft202012Validator = None  # type: ignore[assignment]

SCHEMA_PATH = Path(__file__).with_name("schema") / "ipx-plugin.schema.json"

_IDENT = re.compile(r"^[a-z][a-z0-9_.\-]{1,127}$")
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
_PERMISSION = re.compile(r"^[a-z][a-z0-9_]*:[a-z][a-z0-9_*]*$")
_RANGE_TOKEN = re.compile(r"^(>=|<=|>|<|=)?\d+\.\d+\.\d+$")
_HOSTNAME = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")
_SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")

#: argv 里绝不允许出现的 shell 元字符——entrypoint 是 exec 数组，不是命令行字符串。
_SHELL_META = frozenset(";&|`$<>\n\r")

PLUGIN_TYPES = frozenset({
    "tool", "connector", "model_provider", "trigger", "ui_extension", "knowledge",
})
CAPABILITY_TYPES = frozenset({
    "model", "tool", "retriever", "agent", "answer", "context",
})
RUNTIME_KINDS = frozenset({"process", "container"})
NETWORK_MODES = frozenset({"none", "egress_allowlist"})
LIFECYCLE_SCOPES = frozenset({"application", "workspace", "run"})

#: 与 services/tool_runtime/contract.py 的数值边界保持一致。
MEMORY_RANGE = (16, 4096)
CPU_SECONDS_RANGE = (0.0, 600.0)
TIMEOUT_RANGE = (0.0, 3600.0)

_schema_cache: dict[str, Any] | None = None


class PluginSpecError(ValueError):
    """清单结构或语义非法；``errors`` 聚合全部问题。"""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = tuple(errors)
        super().__init__("; ".join(self.errors) if self.errors else "invalid plugin manifest")


def _load_schema() -> dict[str, Any] | None:
    global _schema_cache
    if _schema_cache is None:
        try:
            _schema_cache = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # pragma: no cover - 开发期文件缺失
            return None
    return _schema_cache


def _check_range(spec: str) -> str | None:
    """宽松 semver range 检查；严格匹配由 harness_kernel 在适配时完成。"""
    tokens = spec.split()
    if not tokens:
        return "compatibility must not be empty"
    for token in tokens:
        if not _RANGE_TOKEN.fullmatch(token):
            return f"compatibility token must be a semver comparator: {token!r}"
    return None


@dataclass(frozen=True, slots=True)
class Capability:
    """插件对外贡献的能力；``type`` 与 ``id`` 对齐 harness_kernel 语义。

    ``tool`` 类型的能力可携带工具契约（description/inputSchema/side_effects），
    供 PLG-07 同步进 ``tool_definitions``；其余字段仅 id 生效。
    """

    type: str
    id: str
    description: str = ""
    input_schema: Mapping[str, Any] | None = None
    side_effects: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"type": self.type, "id": self.id}
        if self.description:
            payload["description"] = self.description
        if self.input_schema is not None:
            payload["inputSchema"] = dict(self.input_schema)
        if self.side_effects:
            payload["side_effects"] = True
        return payload


@dataclass(frozen=True, slots=True)
class Requirement:
    type: str
    id: str
    version: str = ""

    def to_dict(self) -> dict[str, str]:
        payload = {"type": self.type, "id": self.id}
        if self.version:
            payload["version"] = self.version
        return payload


@dataclass(frozen=True, slots=True)
class PluginPackageManifest:
    """一个 IPX 插件包的完整声明（磁盘 ``ipx-plugin.json`` 的对象形态）。"""

    key: str
    name: str
    version: str
    type: str = "tool"
    description: str = ""
    risk_level: int = 0
    runtime: Literal["process", "container"] = "process"
    entrypoint: tuple[str, ...] = ()
    capabilities: tuple[Capability, ...] = ()
    requires: tuple[Requirement, ...] = ()
    optional_requires: tuple[Requirement, ...] = ()
    permissions: tuple[str, ...] = ()
    hooks: tuple[Mapping[str, Any], ...] = ()
    config_schema: Mapping[str, Any] = field(default_factory=dict)
    compatibility: str = ">=1.0.0 <2.0.0"
    lifecycle_scope: str = "application"
    network: Literal["none", "egress_allowlist"] = "none"
    allowed_hosts: tuple[str, ...] = ()
    sandbox: Mapping[str, Any] = field(default_factory=dict)
    marketplace: Mapping[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------
    # 解析与校验
    # ------------------------------------------------------------------
    @classmethod
    def from_dict(cls, payload: Any) -> "PluginPackageManifest":
        errors: list[str] = []
        if not isinstance(payload, Mapping):
            raise PluginSpecError(["manifest must be a JSON object"])

        schema = _load_schema()
        if schema is not None and Draft202012Validator is not None:
            for error in sorted(
                Draft202012Validator(schema).iter_errors(payload),
                key=lambda item: list(item.absolute_path),
            ):
                path = ".".join(str(part) for part in error.absolute_path) or "<root>"
                errors.append(f"{path}: {error.message}")

        def text(name: str, default: str = "") -> str:
            value = payload.get(name, default)
            if not isinstance(value, str):
                errors.append(f"{name} must be a string")
                return default
            return value.strip()

        key = text("key")
        name = text("name")
        version = text("version")
        if key and not _IDENT.fullmatch(key):
            errors.append(f"key must be lower-case namespaced, e.g. acme.cost-guard: {key!r}")
        if not name:
            errors.append("name is required")
        if version and not _SEMVER.fullmatch(version):
            errors.append(f"version must be semver (x.y.z): {version!r}")

        plugin_type = text("type", "tool") or "tool"
        if plugin_type not in PLUGIN_TYPES:
            errors.append(
                f"type must be one of {sorted(PLUGIN_TYPES)}: {plugin_type!r}"
            )

        description = text("description")
        risk_level = payload.get("risk_level", 0)
        if isinstance(risk_level, bool) or not isinstance(risk_level, int) or not 0 <= risk_level <= 3:
            errors.append("risk_level must be an integer within 0..3")
            risk_level = 0

        runtime = text("runtime", "process") or "process"
        if runtime not in RUNTIME_KINDS:
            errors.append(f"runtime must be one of {sorted(RUNTIME_KINDS)}: {runtime!r}")

        entrypoint = cls._entrypoint(payload.get("entrypoint"), errors)

        capabilities = cls._capabilities(payload.get("capabilities"), errors)
        requires = cls._requirements(payload.get("requires"), "requires", errors)
        optional_requires = cls._requirements(
            payload.get("optional_requires"), "optional_requires", errors,
        )

        raw_permissions = payload.get("permissions") or []
        permissions: list[str] = []
        if not isinstance(raw_permissions, (list, tuple)):
            errors.append("permissions must be a list")
        else:
            for item in raw_permissions:
                if not isinstance(item, str) or not _PERMISSION.fullmatch(item):
                    errors.append(
                        f"permission must look like '<resource>:<action>': {item!r}"
                    )
                elif item in permissions:
                    errors.append(f"duplicate permission: {item}")
                else:
                    permissions.append(item)

        hooks = cls._hooks(payload.get("hooks"), errors)

        # L1 语义复检：hook 的 effect 必须有对应 tool 域权限（deny/require_approval
        # 需要 tool:execute，observe 需要 tool:read），插件不能声明它接触不到的干预点。
        if not errors and hooks:
            try:
                L1Manifest(
                    key=key, name=name, version=version,
                    permissions=tuple(permissions),
                    hooks=tuple(HookSpec.from_dict(dict(item)) for item in hooks),
                    description=description, risk_level=risk_level,
                )
            except (ValueError, PermissionError) as error:
                errors.append(str(error))

        config_schema = payload.get("config_schema") or {}
        errors.extend(cls._config_schema(config_schema))

        compatibility = text("compatibility", ">=1.0.0 <2.0.0") or ">=1.0.0 <2.0.0"
        range_error = _check_range(compatibility)
        if range_error:
            errors.append(range_error)

        lifecycle_scope = text("lifecycle_scope", "application") or "application"
        if lifecycle_scope not in LIFECYCLE_SCOPES:
            errors.append(
                f"lifecycle_scope must be one of {sorted(LIFECYCLE_SCOPES)}: "
                f"{lifecycle_scope!r}"
            )

        network = text("network", "none") or "none"
        allowed_hosts = cls._allowed_hosts(payload.get("allowed_hosts"), network, errors)

        sandbox = cls._sandbox(payload.get("sandbox"), errors)

        marketplace = payload.get("marketplace") or {}
        if not isinstance(marketplace, Mapping):
            errors.append("marketplace must be an object")
            marketplace = {}

        if errors:
            raise PluginSpecError(errors)

        return cls(
            key=key, name=name, version=version, type=plugin_type,
            description=description, risk_level=risk_level,
            runtime=runtime, entrypoint=entrypoint,           # type: ignore[arg-type]
            capabilities=tuple(capabilities),
            requires=tuple(requires), optional_requires=tuple(optional_requires),
            permissions=tuple(permissions), hooks=tuple(hooks),
            config_schema=dict(config_schema),
            compatibility=compatibility, lifecycle_scope=lifecycle_scope,
            network=network,                                  # type: ignore[arg-type]
            allowed_hosts=allowed_hosts,
            sandbox=dict(sandbox), marketplace=dict(marketplace),
        )

    @staticmethod
    def _entrypoint(value: Any, errors: list[str]) -> tuple[str, ...]:
        if not isinstance(value, (list, tuple)) or not value:
            errors.append("entrypoint must be a non-empty argv array")
            return ()
        argv: list[str] = []
        for index, item in enumerate(value):
            if not isinstance(item, str) or not item:
                errors.append(f"entrypoint[{index}] must be a non-empty string")
                continue
            meta = sorted(_SHELL_META & set(item))
            if meta:
                errors.append(
                    f"entrypoint[{index}] contains shell metacharacters "
                    f"{''.join(meta)!r}: argv is executed directly, never via a shell"
                )
                continue
            argv.append(item)
        return tuple(argv)

    @staticmethod
    def _capabilities(value: Any, errors: list[str]) -> list[Capability]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            errors.append("capabilities must be a list")
            return []
        capabilities: list[Capability] = []
        seen: set[tuple[str, str]] = set()
        for index, item in enumerate(value):
            if not isinstance(item, Mapping):
                errors.append(f"capabilities[{index}] must be an object")
                continue
            cap_type = item.get("type", "")
            cap_id = item.get("id", "")
            if cap_type not in CAPABILITY_TYPES:
                errors.append(
                    f"capabilities[{index}].type must be one of "
                    f"{sorted(CAPABILITY_TYPES)}: {cap_type!r}"
                )
                continue
            if not isinstance(cap_id, str) or not _IDENT.fullmatch(cap_id):
                errors.append(
                    f"capabilities[{index}].id must be lower-case namespaced: {cap_id!r}"
                )
                continue
            pair = (cap_type, cap_id)
            if pair in seen:
                errors.append(f"duplicate capability: {cap_type}:{cap_id}")
                continue
            seen.add(pair)
            description = item.get("description", "")
            if not isinstance(description, str):
                errors.append(f"capabilities[{index}].description must be a string")
                description = ""
            input_schema = item.get("inputSchema") or item.get("input_schema")
            if input_schema is not None:
                if not isinstance(input_schema, Mapping):
                    errors.append(
                        f"capabilities[{index}].inputSchema must be an object"
                    )
                    input_schema = None
                elif input_schema.get("type") != "object":
                    errors.append(
                        f"capabilities[{index}].inputSchema.type must be 'object'"
                    )
                elif input_schema.get("additionalProperties") is not False:
                    errors.append(
                        f"capabilities[{index}].inputSchema must set "
                        "additionalProperties=false"
                    )
            side_effects = item.get("side_effects", False)
            if not isinstance(side_effects, bool):
                errors.append(
                    f"capabilities[{index}].side_effects must be a boolean"
                )
                side_effects = False
            capabilities.append(Capability(
                type=cap_type, id=cap_id, description=description[:1000],
                input_schema=dict(input_schema) if input_schema else None,
                side_effects=side_effects,
            ))
        return capabilities

    @staticmethod
    def _requirements(
        value: Any, label: str, errors: list[str],
    ) -> list[Requirement]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            errors.append(f"{label} must be a list")
            return []
        requirements: list[Requirement] = []
        seen: set[tuple[str, str]] = set()
        for index, item in enumerate(value):
            if isinstance(item, str):
                cap_type, sep, cap_id = item.partition(":")
                version = ""
            elif isinstance(item, Mapping):
                cap_type = item.get("type", "")
                cap_id = item.get("id", "")
                version = item.get("version") or ""
                sep = ":"
            else:
                errors.append(f"{label}[{index}] must be a 'type:id' string or object")
                continue
            if not sep:
                errors.append(f"{label}[{index}] must be 'type:id': {item!r}")
                continue
            if cap_type not in CAPABILITY_TYPES:
                errors.append(
                    f"{label}[{index}].type must be one of "
                    f"{sorted(CAPABILITY_TYPES)}: {cap_type!r}"
                )
                continue
            if not isinstance(cap_id, str) or not _IDENT.fullmatch(cap_id):
                errors.append(
                    f"{label}[{index}].id must be lower-case namespaced: {cap_id!r}"
                )
                continue
            if version and _check_range(str(version)):
                errors.append(f"{label}[{index}].version: invalid semver range {version!r}")
                continue
            pair = (cap_type, cap_id)
            if pair in seen:
                errors.append(f"duplicate {label} entry: {cap_type}:{cap_id}")
                continue
            seen.add(pair)
            requirements.append(
                Requirement(type=cap_type, id=cap_id, version=str(version or ""))
            )
        return requirements

    @staticmethod
    def _hooks(value: Any, errors: list[str]) -> list[Mapping[str, Any]]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            errors.append("hooks must be a list")
            return []
        hooks: list[Mapping[str, Any]] = []
        for index, item in enumerate(value):
            if not isinstance(item, Mapping):
                errors.append(f"hooks[{index}] must be an object")
                continue
            try:
                hook = HookSpec.from_dict(dict(item))
            except ValueError as error:
                errors.append(f"hooks[{index}]: {error}")
                continue
            hooks.append(hook.to_dict())
        return hooks

    @staticmethod
    def _config_schema(value: Any) -> list[str]:
        if not isinstance(value, Mapping):
            return ["config_schema must be a JSON Schema object"]
        if not value:
            return []
        errors: list[str] = []
        if value.get("type") != "object":
            errors.append("config_schema.type must be 'object'")
        if "additionalProperties" not in value:
            errors.append(
                "config_schema must declare additionalProperties explicitly "
                "(false to close, or true to allow extras)"
            )
        return errors

    @staticmethod
    def _allowed_hosts(value: Any, network: str, errors: list[str]) -> tuple[str, ...]:
        if value is None:
            value = []
        if not isinstance(value, (list, tuple)):
            errors.append("allowed_hosts must be a list")
            return ()
        hosts: list[str] = []
        for item in value:
            if not isinstance(item, str) or not _HOSTNAME.fullmatch(item):
                errors.append(f"invalid allowed host: {item!r}")
                continue
            if item in hosts:
                continue
            hosts.append(item)
        if network == "egress_allowlist" and not hosts:
            errors.append("network 'egress_allowlist' requires allowed_hosts")
        if network == "none" and hosts:
            errors.append("allowed_hosts is only valid with network 'egress_allowlist'")
        return tuple(hosts)

    @staticmethod
    def _sandbox(value: Any, errors: list[str]) -> dict[str, Any]:
        if value is None:
            return {}
        if not isinstance(value, Mapping):
            errors.append("sandbox must be an object")
            return {}
        sandbox = dict(value)
        memory = sandbox.get("max_memory_mb")
        if memory is not None and (
            isinstance(memory, bool) or not isinstance(memory, int)
            or not MEMORY_RANGE[0] <= memory <= MEMORY_RANGE[1]
        ):
            errors.append(f"sandbox.max_memory_mb must be within {MEMORY_RANGE[0]}..{MEMORY_RANGE[1]}")
        cpu = sandbox.get("max_cpu_seconds")
        if cpu is not None and (
            isinstance(cpu, bool) or not isinstance(cpu, (int, float))
            or not CPU_SECONDS_RANGE[0] <= float(cpu) <= CPU_SECONDS_RANGE[1]
        ):
            errors.append(f"sandbox.max_cpu_seconds must be within {CPU_SECONDS_RANGE[0]}..{CPU_SECONDS_RANGE[1]}")
        timeout = sandbox.get("timeout_seconds")
        if timeout is not None and (
            isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not TIMEOUT_RANGE[0] <= float(timeout) <= TIMEOUT_RANGE[1]
        ):
            errors.append(f"sandbox.timeout_seconds must be within {TIMEOUT_RANGE[0]}..{TIMEOUT_RANGE[1]}")
        return sandbox

    # ------------------------------------------------------------------
    # 序列化与摘要
    # ------------------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "version": self.version,
            "type": self.type,
            "description": self.description,
            "risk_level": self.risk_level,
            "runtime": self.runtime,
            "entrypoint": list(self.entrypoint),
            "capabilities": [item.to_dict() for item in self.capabilities],
            "requires": [item.to_dict() for item in self.requires],
            "optional_requires": [item.to_dict() for item in self.optional_requires],
            "permissions": list(self.permissions),
            "hooks": [dict(item) for item in self.hooks],
            "config_schema": dict(self.config_schema),
            "compatibility": self.compatibility,
            "lifecycle_scope": self.lifecycle_scope,
            "network": self.network,
            "allowed_hosts": list(self.allowed_hosts),
            "sandbox": dict(self.sandbox),
            "marketplace": dict(self.marketplace),
        }

    @classmethod
    def from_json(cls, text: str) -> "PluginPackageManifest":
        try:
            payload = json.loads(text)
        except ValueError as error:
            raise PluginSpecError([f"manifest is not valid JSON: {error}"]) from error
        return cls.from_dict(payload)

    def digest(self) -> str:
        """规范化 JSON 的 SHA-256；键序无关，作为版本制品摘要。"""
        canonical = json.dumps(
            self.to_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_package_dir(root: Path | str) -> PluginPackageManifest:
    """读取并校验 ``<root>/ipx-plugin.json``，同时确认入口文件存在。"""
    root = Path(root)
    manifest_path = root / "ipx-plugin.json"
    if not manifest_path.is_file():
        raise PluginSpecError([f"missing manifest: {manifest_path}"])
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise PluginSpecError([f"manifest is not valid JSON: {error}"]) from error
    manifest = PluginPackageManifest.from_dict(payload)

    # argv[0] 若是相对路径，必须落在包内且真实存在——防止安装后启动即失败。
    head = manifest.entrypoint[0]
    if "/" in head or head.endswith(".py"):
        candidate = (root / head).resolve()
        if not str(candidate).startswith(str(root.resolve())):
            raise PluginSpecError([f"entrypoint escapes the package directory: {head}"])
        if not candidate.exists():
            raise PluginSpecError([f"entrypoint does not exist: {head}"])
    return manifest

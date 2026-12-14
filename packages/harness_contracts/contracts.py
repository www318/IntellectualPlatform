"""Stable contracts of the Harness kernel.

This layer deliberately depends on the standard library only. The kernel is
not allowed to import API routers, the database or a concrete RAG/Agent
implementation, so the contracts must stay free of those concepts:
``RunRequest`` carries a plugin configuration instead of ``agent_id`` or
``kb_id``.

P0 defines data structures, validation and JSON schemas. It does not change
runtime behaviour; adapters that map the existing Agent/RAG pipeline onto
these contracts arrive in P1.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence

from .versioning import VersionError, validate_range

# Plugin keys and capability ids share one identifier shape, e.g. "ipx.rag.knowledge".
_IDENT = re.compile(r"^[a-z][a-z0-9_.\-]{1,127}$")
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
_PERMISSION = re.compile(r"^[a-z][a-z0-9_]*:[a-z][a-z0-9_*]*$")

PERMISSION_MODES = frozenset({"auto", "default", "read_only"})
STEP_STATUSES = frozenset({
    "completed", "failed", "waiting_approval", "waiting_input", "skipped",
})
EVENT_TYPES = frozenset({
    "run", "plan", "step", "delta", "evidence", "answer",
    "question", "approval", "error", "done", "harness_started",
})
RISK_LEVELS = frozenset({"LOW", "MEDIUM", "HIGH", "CRITICAL"})


class ContractError(ValueError):
    """A contract value violates the kernel's published shape."""


class RunState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_INPUT = "waiting_input"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class PluginTrust(str, Enum):
    """How a plugin is delivered; see the architecture spec, section 5.1."""

    DECLARATIVE = "declarative"
    BUILTIN = "builtin"
    SUBPROCESS = "subprocess"


class CapabilityType(str, Enum):
    MODEL = "model"
    TOOL = "tool"
    RETRIEVER = "retriever"
    AGENT = "agent"
    ANSWER = "answer"
    CONTEXT = "context"


class LifecycleScope(str, Enum):
    """How long a plugin instance may live; see the kernel spec, section 5.3."""

    APPLICATION = "application"
    WORKSPACE = "workspace"
    RUN = "run"


def _text(value: Any, name: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ContractError(f"{name} must be a string")
    value = value.strip()
    if not value and not allow_empty:
        raise ContractError(f"{name} must not be empty")
    return value


def _ident(value: Any, name: str) -> str:
    value = _text(value, name)
    if not _IDENT.fullmatch(value):
        raise ContractError(f"{name} must match {_IDENT.pattern}: {value!r}")
    return value


def _mapping(value: Any, name: str) -> Mapping[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ContractError(f"{name} must be a mapping")
    return dict(value)


@dataclass(frozen=True, slots=True)
class RunRequest:
    """One kernel run, independent of Agent and RAG business concepts."""

    tenant_id: str
    user_id: str
    question: str
    harness: str = "ipx.native"
    conversation_id: str | None = None
    plugin_config: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    permission_mode: str = "auto"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "tenant_id", _text(self.tenant_id, "tenant_id"))
        object.__setattr__(self, "user_id", _text(self.user_id, "user_id"))
        object.__setattr__(self, "question", _text(self.question, "question"))
        object.__setattr__(self, "harness", _ident(self.harness, "harness"))
        if self.conversation_id is not None:
            object.__setattr__(
                self, "conversation_id", _text(self.conversation_id, "conversation_id"),
            )
        if self.permission_mode not in PERMISSION_MODES:
            raise ContractError(
                f"permission_mode must be one of {sorted(PERMISSION_MODES)}"
            )
        config: dict[str, Mapping[str, Any]] = {}
        for key, value in _mapping(self.plugin_config, "plugin_config").items():
            config[_ident(key, "plugin_config key")] = _mapping(
                value, f"plugin_config[{key}]",
            )
        object.__setattr__(self, "plugin_config", config)
        object.__setattr__(self, "metadata", _mapping(self.metadata, "metadata"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "user_id": self.user_id,
            "question": self.question,
            "harness": self.harness,
            "conversation_id": self.conversation_id,
            "plugin_config": dict(self.plugin_config),
            "permission_mode": self.permission_mode,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True, slots=True)
class Capability:
    type: CapabilityType
    id: str

    def __post_init__(self) -> None:
        if not isinstance(self.type, CapabilityType):
            try:
                object.__setattr__(self, "type", CapabilityType(self.type))
            except ValueError as error:
                raise ContractError(f"unsupported capability type: {self.type!r}") from error
        object.__setattr__(self, "id", _ident(self.id, "capability id"))

    def to_dict(self) -> dict[str, str]:
        return {"type": self.type.value, "id": self.id}


@dataclass(frozen=True, slots=True)
class Requirement:
    """A capability another plugin must (or may) provide.

    ``version`` is an optional range matched against the *provider's* plugin
    version, e.g. ``">=1.2.0 <2.0.0"``.
    """

    type: CapabilityType
    id: str
    version: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.type, CapabilityType):
            try:
                object.__setattr__(self, "type", CapabilityType(self.type))
            except ValueError as error:
                raise ContractError(
                    f"unsupported requirement type: {self.type!r}"
                ) from error
        object.__setattr__(self, "id", _ident(self.id, "requirement id"))
        version = _text(self.version, "requirement version", allow_empty=True)
        if version:
            _check_range(version, "requirement version")
        object.__setattr__(self, "version", version)

    @classmethod
    def from_value(cls, value: Any) -> "Requirement":
        """Accept a ``"retriever:knowledge"`` string or a manifest mapping."""
        if isinstance(value, Requirement):
            return value
        if isinstance(value, str):
            capability_type, _, capability_id = value.strip().partition(":")
            if not _:
                raise ContractError(
                    f"requirement shorthand must be 'type:id': {value!r}"
                )
            return cls(type=capability_type, id=capability_id)
        if isinstance(value, Mapping):
            return cls(
                type=value.get("type", ""),
                id=value.get("id", ""),
                version=value.get("version") or "",
            )
        raise ContractError(f"invalid requirement: {value!r}")

    def to_dict(self) -> dict[str, str]:
        payload = {"type": self.type.value, "id": self.id}
        if self.version:
            payload["version"] = self.version
        return payload


def _check_range(spec: str, name: str) -> str:
    try:
        validate_range(spec)
    except VersionError as error:
        raise ContractError(f"{name} must be a semver range: {error}") from error
    return spec


def _pair(requirement: Requirement) -> tuple[str, str]:
    return requirement.type.value, requirement.id


def _requirements(values: Sequence[Any], name: str) -> tuple[Requirement, ...]:
    requirements = tuple(Requirement.from_value(item) for item in values)
    seen: set[tuple[str, str]] = set()
    for requirement in requirements:
        pair = (requirement.type.value, requirement.id)
        if pair in seen:
            raise ContractError(f"duplicate {name} entry: {pair}")
        seen.add(pair)
    return requirements


@dataclass(frozen=True, slots=True)
class PluginManifest:
    key: str
    name: str
    version: str
    trust: PluginTrust
    capabilities: Sequence[Capability] = ()
    config_schema: Mapping[str, Any] = field(default_factory=dict)
    permissions: Sequence[str] = ()
    hooks: Sequence[Mapping[str, Any]] = ()
    description: str = ""
    requires: Sequence[Requirement] = ()
    optional_requires: Sequence[Requirement] = ()
    compatibility: str = ">=1.0.0 <2.0.0"
    lifecycle_scope: LifecycleScope = LifecycleScope.APPLICATION

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", _ident(self.key, "plugin key"))
        object.__setattr__(self, "name", _text(self.name, "name"))
        version = _text(self.version, "version")
        if not _SEMVER.fullmatch(version):
            raise ContractError(f"version must be semver (x.y.z): {version!r}")
        object.__setattr__(self, "version", version)
        if not isinstance(self.trust, PluginTrust):
            try:
                object.__setattr__(self, "trust", PluginTrust(self.trust))
            except ValueError as error:
                raise ContractError(f"unsupported trust level: {self.trust!r}") from error
        capabilities = tuple(self.capabilities)
        seen: set[tuple[str, str]] = set()
        for capability in capabilities:
            if not isinstance(capability, Capability):
                raise ContractError("capabilities must contain Capability values")
            pair = (capability.type.value, capability.id)
            if pair in seen:
                raise ContractError(f"duplicate capability: {pair}")
            seen.add(pair)
        object.__setattr__(self, "capabilities", capabilities)
        permissions = tuple(_text(item, "permission") for item in self.permissions)
        for permission in permissions:
            if not _PERMISSION.fullmatch(permission):
                raise ContractError(f"invalid permission: {permission!r}")
        object.__setattr__(self, "permissions", permissions)
        object.__setattr__(
            self, "config_schema", _mapping(self.config_schema, "config_schema"),
        )
        object.__setattr__(self, "hooks", tuple(self.hooks))
        object.__setattr__(self, "description", _text(
            self.description, "description", allow_empty=True,
        ))
        requires = _requirements(self.requires, "requires")
        optional_requires = _requirements(self.optional_requires, "optional_requires")
        overlap = {_pair(item) for item in requires} & {
            _pair(item) for item in optional_requires
        }
        if overlap:
            raise ContractError(
                "a requirement cannot be both required and optional: "
                + ", ".join(f"{kind}:{ident}" for kind, ident in sorted(overlap))
            )
        object.__setattr__(self, "requires", requires)
        object.__setattr__(self, "optional_requires", optional_requires)
        object.__setattr__(
            self, "compatibility",
            _check_range(_text(self.compatibility, "compatibility"), "compatibility"),
        )
        if not isinstance(self.lifecycle_scope, LifecycleScope):
            try:
                object.__setattr__(
                    self, "lifecycle_scope", LifecycleScope(self.lifecycle_scope),
                )
            except ValueError as error:
                raise ContractError(
                    f"unsupported lifecycle scope: {self.lifecycle_scope!r}"
                ) from error

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PluginManifest":
        if not isinstance(payload, Mapping):
            raise ContractError("plugin manifest must be a mapping")
        raw_capabilities = payload.get("capabilities") or []
        if not isinstance(raw_capabilities, Sequence) or isinstance(raw_capabilities, (str, bytes)):
            raise ContractError("capabilities must be a list")
        capabilities: list[Capability] = []
        for item in raw_capabilities:
            if not isinstance(item, Mapping):
                raise ContractError("each capability must be a mapping")
            capabilities.append(Capability(item.get("type", ""), item.get("id", "")))
        return cls(
            key=payload.get("key", ""),
            name=payload.get("name", ""),
            version=payload.get("version", ""),
            trust=payload.get("trust", ""),
            capabilities=tuple(capabilities),
            config_schema=payload.get("config_schema") or {},
            permissions=tuple(payload.get("permissions") or []),
            hooks=tuple(payload.get("hooks") or []),
            description=payload.get("description") or "",
            requires=tuple(payload.get("requires") or []),
            optional_requires=tuple(payload.get("optional_requires") or []),
            compatibility=payload.get("compatibility") or ">=1.0.0 <2.0.0",
            lifecycle_scope=payload.get("lifecycle_scope") or "application",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "version": self.version,
            "trust": self.trust.value,
            "capabilities": [capability.to_dict() for capability in self.capabilities],
            "config_schema": dict(self.config_schema),
            "permissions": list(self.permissions),
            "hooks": [dict(hook) for hook in self.hooks],
            "description": self.description,
            "requires": [requirement.to_dict() for requirement in self.requires],
            "optional_requires": [
                requirement.to_dict() for requirement in self.optional_requires
            ],
            "compatibility": self.compatibility,
            "lifecycle_scope": self.lifecycle_scope.value,
        }


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str = ""
    parameters: Mapping[str, Any] = field(default_factory=dict)
    risk_level: str = "HIGH"
    requires_approval: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _ident(self.name, "tool name"))
        object.__setattr__(
            self, "description", _text(self.description, "description", allow_empty=True),
        )
        object.__setattr__(self, "parameters", _mapping(self.parameters, "parameters"))
        if self.risk_level not in RISK_LEVELS:
            raise ContractError(f"risk_level must be one of {sorted(RISK_LEVELS)}")


@dataclass(frozen=True, slots=True)
class Evidence:
    evidence_id: str
    source: str
    title: str
    url: str | None = None
    score: float = 0.0
    excerpt: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_id", _text(self.evidence_id, "evidence_id"))
        object.__setattr__(self, "source", _text(self.source, "source"))
        object.__setattr__(self, "title", _text(self.title, "title"))
        if self.url is not None:
            object.__setattr__(self, "url", _text(self.url, "url"))
        if isinstance(self.score, bool) or not isinstance(self.score, (int, float)):
            raise ContractError("score must be a number")
        if not math.isfinite(float(self.score)):
            raise ContractError("score must be finite")
        object.__setattr__(self, "score", float(self.score))
        object.__setattr__(
            self, "excerpt", _text(self.excerpt, "excerpt", allow_empty=True),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "source": self.source,
            "title": self.title,
            "url": self.url,
            "score": self.score,
            "excerpt": self.excerpt,
        }


@dataclass(frozen=True, slots=True)
class Citation:
    evidence_id: str
    title: str
    url: str | None = None
    published_at: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_id", _text(self.evidence_id, "evidence_id"))
        object.__setattr__(self, "title", _text(self.title, "title"))
        if self.url is not None:
            object.__setattr__(self, "url", _text(self.url, "url"))
        if self.published_at is not None:
            object.__setattr__(
                self, "published_at", _text(self.published_at, "published_at"),
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "title": self.title,
            "url": self.url,
            "published_at": self.published_at,
        }


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    citations: Sequence[Citation] = ()
    usage: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "text", _text(self.text, "text", allow_empty=True))
        citations = tuple(self.citations)
        if any(not isinstance(item, Citation) for item in citations):
            raise ContractError("citations must contain Citation values")
        object.__setattr__(self, "citations", citations)
        object.__setattr__(self, "usage", _mapping(self.usage, "usage"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "citations": [citation.to_dict() for citation in self.citations],
            "usage": dict(self.usage),
        }


@dataclass(frozen=True, slots=True)
class ModelResult:
    text: str
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "text", _text(self.text, "text", allow_empty=True))
        for name in ("prompt_tokens", "completion_tokens", "latency_ms"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ContractError(f"{name} must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class Step:
    step_id: str
    tool: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    depends_on: Sequence[str] = ()
    description: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "step_id", _text(self.step_id, "step_id"))
        object.__setattr__(self, "tool", _ident(self.tool, "tool"))
        object.__setattr__(self, "arguments", _mapping(self.arguments, "arguments"))
        object.__setattr__(
            self, "depends_on",
            tuple(_text(item, "depends_on") for item in self.depends_on),
        )
        object.__setattr__(
            self, "description", _text(self.description, "description", allow_empty=True),
        )


@dataclass(frozen=True, slots=True)
class StepOutcome:
    step_id: str
    tool: str
    status: str
    result: Any = None
    error: str = ""
    duration_ms: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "step_id", _text(self.step_id, "step_id"))
        object.__setattr__(self, "tool", _ident(self.tool, "tool"))
        if self.status not in STEP_STATUSES:
            raise ContractError(f"status must be one of {sorted(STEP_STATUSES)}")
        object.__setattr__(self, "error", _text(self.error, "error", allow_empty=True))
        if isinstance(self.duration_ms, bool) or not isinstance(self.duration_ms, int):
            raise ContractError("duration_ms must be an integer")
        if self.duration_ms < 0:
            raise ContractError("duration_ms must not be negative")

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "tool": self.tool,
            "status": self.status,
            "result": self.result,
            "error": self.error,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True, slots=True)
class RunEvent:
    event_type: str
    run_id: str
    sequence_no: int
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.event_type not in EVENT_TYPES:
            raise ContractError(f"unsupported event_type: {self.event_type!r}")
        object.__setattr__(self, "run_id", _text(self.run_id, "run_id"))
        if isinstance(self.sequence_no, bool) or not isinstance(self.sequence_no, int):
            raise ContractError("sequence_no must be an integer")
        if self.sequence_no < 0:
            raise ContractError("sequence_no must not be negative")
        object.__setattr__(self, "payload", _mapping(self.payload, "payload"))

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RunEvent":
        if not isinstance(payload, Mapping):
            raise ContractError("run event must be a mapping")
        return cls(
            event_type=str(payload.get("event_type", "")),
            run_id=payload.get("run_id", ""),
            sequence_no=payload.get("sequence_no", -1),
            payload=payload.get("payload") or {},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": self.event_type,
            "run_id": self.run_id,
            "sequence_no": self.sequence_no,
            "payload": dict(self.payload),
        }

"""Harness capability contract: declared, verified and effective.

Three layers, deliberately kept apart:

* **Declared** — what a Harness registration says it supports. It is user
  editable and grants nothing.
* **Verified** — what the platform could actually confirm about the adapter,
  the wire protocol and the execution isolation. It is generated on the server
  from the adapter/config; clients and external processes cannot write it.
* **Effective** — what this Run is allowed to use. It is the intersection of
  declared, verified, tenant policy and Run authorization, additionally gated
  by the Harness enabled flag and the global tool-proxy kill switch.

HARNESS-01 froze the contract; HARNESS-02 added the execution-isolation
boundary. Isolation flags are now driven by a Sandbox Supervisor probe, but the
only bundled provider is ``unsupported``: until a real OS-level provider proves
every dimension, ``controlled_tool_execution`` stays ``False`` and external
Harness tool calls remain fail-closed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Iterable, Mapping

from services.agent_runtime.harness import (
    LEGACY_CAPABILITY_FLAGS,
    SUPPORTED_PROTOCOL_VERSIONS,
    HarnessCapabilities,
)
from services.agent_runtime.isolation import probe_isolation

TOOL_PROXY_PROTOCOL_V1 = "ipx-tool-proxy-v1"
TOOL_PROXY_PROTOCOLS = (TOOL_PROXY_PROTOCOL_V1,)
WIRE_PROTOCOLS = ("ipx-jsonl", "acp")
VERIFICATION_STATUSES = ("verified", "unverified", "unsupported", "failed")

#: Environment variable that engages the platform-wide tool-proxy kill switch.
KILL_SWITCH_ENV = "IPX_DISABLE_HARNESS_TOOL_PROXY"
_TRUTHY = frozenset({"1", "true", "yes", "on"})

_DECLARED_KEYS = frozenset({
    "tool_proxy_protocols",
    "native_tools_disabled",
    "tool_request_proxy",
    "tool_result_input",
    "approval_wait",
    "supported_protocol_versions",
})
_BOOLEAN_DECLARED_KEYS = (
    "native_tools_disabled",
    "tool_request_proxy",
    "tool_result_input",
    "approval_wait",
)
_LIST_DECLARED_KEYS = {
    "tool_proxy_protocols": TOOL_PROXY_PROTOCOLS,
    "supported_protocol_versions": SUPPORTED_PROTOCOL_VERSIONS,
}


class CapabilityContractError(ValueError):
    """The declared capability payload violates the contract."""


def _unique_names(values: Iterable[str], *, limit: int = 8) -> list[str]:
    cleaned: list[str] = []
    for value in values:
        if value not in cleaned:
            cleaned.append(value)
    if len(cleaned) > limit:
        raise CapabilityContractError(f"最多 {limit} 项协议版本")
    return cleaned


def normalize_declared_capabilities(raw: Any) -> dict[str, Any]:
    """Validate and normalize the extended declared capability block.

    Unknown keys are rejected — this is also how server-owned verification
    fields are kept out of a user-editable payload.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise CapabilityContractError("declared_capabilities 必须是对象")
    unknown = sorted(set(raw) - _DECLARED_KEYS)
    if unknown:
        raise CapabilityContractError(
            f"declared_capabilities 包含未知字段: {', '.join(unknown)}"
        )
    cleaned: dict[str, Any] = {}
    for key in _BOOLEAN_DECLARED_KEYS:
        if key in raw:
            value = raw[key]
            if not isinstance(value, bool):
                raise CapabilityContractError(f"declared_capabilities.{key} 必须是布尔值")
            cleaned[key] = value
    for key, allowed in _LIST_DECLARED_KEYS.items():
        if key not in raw:
            continue
        value = raw[key]
        if not isinstance(value, list) or len(value) > 8:
            raise CapabilityContractError(f"declared_capabilities.{key} 必须是最多 8 项的列表")
        names: list[str] = []
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise CapabilityContractError(f"declared_capabilities.{key} 只能包含字符串")
            item = item.strip()
            if item not in allowed:
                raise CapabilityContractError(
                    f"不支持的协议版本: {item}；只支持 {', '.join(allowed)}"
                )
            names.append(item)
        cleaned[key] = _unique_names(names)
    return cleaned


@dataclass(frozen=True)
class DeclaredCapabilities:
    """A Harness' declared capabilities; never an authorization source."""

    streaming: bool = False
    interrupt: bool = False
    resume: bool = False
    tools: bool = False
    usage_reporting: bool = False
    approval: bool = False
    heartbeat: bool = False
    checkpoint: bool = False
    sandbox: bool = False
    tool_proxy_protocols: tuple[str, ...] = ()
    native_tools_disabled: bool = False
    tool_request_proxy: bool = False
    tool_result_input: bool = False
    approval_wait: bool = False
    supported_protocol_versions: tuple[str, ...] = ()

    @classmethod
    def from_sources(
        cls,
        kind: str,
        config: Mapping[str, Any] | None,
        legacy_flags: Iterable[str] = (),
        *,
        adapters: Iterable[str] = (),
    ) -> "DeclaredCapabilities":
        """Merge legacy registry flags, adapter defaults and extended config.

        Missing extended fields fall back to safe defaults (all disabled/empty),
        so Harness records created before HARNESS-01 keep working unchanged.
        """
        config = config if isinstance(config, dict) else {}
        flags = {name for name in legacy_flags if name in LEGACY_CAPABILITY_FLAGS}
        if not flags:
            flags = {name for name in adapters if name in LEGACY_CAPABILITY_FLAGS}
        raw = config.get("declared_capabilities")
        extended = raw if isinstance(raw, dict) else {}
        values: dict[str, Any] = {name: name in flags for name in LEGACY_CAPABILITY_FLAGS}
        for key in _BOOLEAN_DECLARED_KEYS:
            value = extended.get(key)
            values[key] = value if isinstance(value, bool) else False
        for key in _LIST_DECLARED_KEYS:
            value = extended.get(key)
            values[key] = tuple(
                item for item in (value or []) if isinstance(item, str)
            ) if isinstance(value, (list, tuple)) else ()
        return cls(**values)

    def as_dict(self) -> dict[str, Any]:
        declared: dict[str, Any] = {name: getattr(self, name) for name in LEGACY_CAPABILITY_FLAGS}
        declared.update({
            "tool_proxy_protocols": list(self.tool_proxy_protocols),
            "native_tools_disabled": self.native_tools_disabled,
            "tool_request_proxy": self.tool_request_proxy,
            "tool_result_input": self.tool_result_input,
            "approval_wait": self.approval_wait,
            "supported_protocol_versions": list(self.supported_protocol_versions),
        })
        return declared


@dataclass(frozen=True)
class VerifiedCapabilities:
    """Server-generated facts about this Harness instance.

    ``verification_status`` covers adapter/protocol compatibility. The
    isolation flags describe OS-level execution isolation; until an isolation
    provider lands they are always ``False``.
    """

    adapter_support: bool = False
    protocol_compatible: bool = False
    tool_request_proxy: bool = False
    tool_result_input: bool = False
    filesystem_isolation: bool = False
    network_isolation: bool = False
    process_isolation: bool = False
    resource_limits: bool = False
    credential_isolation: bool = False
    verification_status: str = "unsupported"
    verification_source: str = "server:harness_capability_probe"
    verified_at: str = ""
    failure_reason: str = ""

    @property
    def isolation_ready(self) -> bool:
        return all((
            self.filesystem_isolation,
            self.network_isolation,
            self.process_isolation,
            self.resource_limits,
            self.credential_isolation,
        ))

    def as_dict(self) -> dict[str, Any]:
        return {
            "adapter_support": self.adapter_support,
            "protocol_compatible": self.protocol_compatible,
            "tool_request_proxy": self.tool_request_proxy,
            "tool_result_input": self.tool_result_input,
            "filesystem_isolation": self.filesystem_isolation,
            "network_isolation": self.network_isolation,
            "process_isolation": self.process_isolation,
            "resource_limits": self.resource_limits,
            "credential_isolation": self.credential_isolation,
            "verification_status": self.verification_status,
            "verification_source": self.verification_source,
            "verified_at": self.verified_at,
            "failure_reason": self.failure_reason,
        }


@dataclass(frozen=True)
class TenantHarnessPolicy:
    """Tenant-level switch board; deny by default for anything privileged."""

    allow_message_streaming: bool = True
    allow_usage_reporting: bool = True
    allow_tool_proxy: bool = False
    allow_approval_wait: bool = False


@dataclass(frozen=True)
class RunHarnessAuthorization:
    """Authorization for this specific Run; defaults deny the proxy."""

    allow_tool_proxy: bool = False
    allow_native_tools: bool = True


@dataclass(frozen=True)
class EffectiveCapabilities:
    """What this Run may actually use, plus the reason when it is disabled."""

    message_streaming: bool = False
    usage_reporting: bool = False
    controlled_tool_execution: bool = False
    approval_wait: bool = False
    native_tool_execution: bool = False
    tool_proxy_disabled_reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "message_streaming": self.message_streaming,
            "usage_reporting": self.usage_reporting,
            "controlled_tool_execution": self.controlled_tool_execution,
            "approval_wait": self.approval_wait,
            "native_tool_execution": self.native_tool_execution,
            "tool_proxy_disabled_reason": self.tool_proxy_disabled_reason,
        }


def global_tool_proxy_kill_switch(environ: Mapping[str, str] | None = None) -> bool:
    """The platform-wide kill switch; engaged by an explicit truthy value."""
    env = os.environ if environ is None else environ
    return str(env.get(KILL_SWITCH_ENV, "")).strip().lower() in _TRUTHY


def verify_capabilities(
    kind: str,
    config: Mapping[str, Any] | None,
    *,
    protocol: str | None = None,
    now: datetime | None = None,
) -> VerifiedCapabilities:
    """Probe what the platform can actually verify about this Harness.

    This never trusts the declared payload. Isolation comes from the Sandbox
    Supervisor's provider probe; without a provider that proves all five
    dimensions the result stays ``unsupported`` with every flag ``False``.
    """
    config = config if isinstance(config, dict) else {}
    normalized = (kind or "native").strip().lower()
    timestamp = (now or datetime.now(UTC)).isoformat()

    if normalized == "native":
        return VerifiedCapabilities(
            adapter_support=True,
            protocol_compatible=True,
            verification_status="verified",
            verification_source="server:adapter_registry",
            verified_at=timestamp,
        )

    command = config.get("command")
    if (
        not isinstance(command, list) or not command
        or not all(isinstance(item, str) and item and "\x00" not in item for item in command)
    ):
        return VerifiedCapabilities(
            verification_status="failed",
            verified_at=timestamp,
            failure_reason="未配置可执行命令（config.command）",
        )

    wire = "acp" if normalized == "acp" else str(protocol or config.get("protocol") or "ipx-jsonl")
    wire = wire.strip().lower()
    if wire not in WIRE_PROTOCOLS:
        return VerifiedCapabilities(
            adapter_support=True,
            verification_status="failed",
            verified_at=timestamp,
            failure_reason=f"协议配置无效：{wire}；只支持 ipx-jsonl 或 acp",
        )

    probe = probe_isolation()
    isolated = probe.ready
    return VerifiedCapabilities(
        adapter_support=True,
        protocol_compatible=True,
        filesystem_isolation=probe.filesystem if isolated else False,
        network_isolation=probe.network if isolated else False,
        process_isolation=probe.process if isolated else False,
        resource_limits=probe.resource_limits if isolated else False,
        credential_isolation=probe.credentials if isolated else False,
        verification_status="verified" if isolated else "unsupported",
        verification_source=probe.source,
        verified_at=timestamp,
        failure_reason="" if isolated else (probe.reason or "没有可验证的隔离 Provider"),
    )


def resolve_effective_capabilities(
    *,
    kind: str,
    declared: DeclaredCapabilities,
    verified: VerifiedCapabilities,
    harness_enabled: bool = True,
    kill_switch: bool = False,
    tenant_policy: TenantHarnessPolicy | None = None,
    run_authorization: RunHarnessAuthorization | None = None,
) -> EffectiveCapabilities:
    """Intersect every authorization layer; fail closed on any missing proof."""
    policy = tenant_policy or TenantHarnessPolicy()
    authorization = run_authorization or RunHarnessAuthorization()
    normalized = (kind or "native").strip().lower()
    active = bool(harness_enabled)

    streaming = active and declared.streaming and verified.adapter_support and policy.allow_message_streaming
    usage = active and declared.usage_reporting and verified.adapter_support and policy.allow_usage_reporting

    declares_protocol = TOOL_PROXY_PROTOCOL_V1 in declared.tool_proxy_protocols
    verified_proxy = (
        verified.verification_status == "verified"
        and verified.tool_request_proxy
        and verified.isolation_ready
    )
    controlled = bool(
        active
        and not kill_switch
        and declared.tool_request_proxy
        and declares_protocol
        and verified_proxy
        and policy.allow_tool_proxy
        and authorization.allow_tool_proxy
    )
    approval = bool(
        controlled
        and not kill_switch
        and declared.approval_wait
        and policy.allow_approval_wait
    )
    # Native tools are executed by IPX's own executor for the built-in loop.
    # An external Harness executing tools inside its own process is never
    # authorized: that path bypasses approval and Files Scope.
    native_tools = bool(
        active
        and normalized == "native"
        and declared.tools
        and authorization.allow_native_tools
    )

    reason = "" if controlled else _proxy_disabled_reason(
        active=active,
        kill_switch=kill_switch,
        declared=declared,
        declares_protocol=declares_protocol,
        verified=verified,
        policy=policy,
        authorization=authorization,
    )
    return EffectiveCapabilities(
        message_streaming=streaming,
        usage_reporting=usage,
        controlled_tool_execution=controlled,
        approval_wait=approval,
        native_tool_execution=native_tools,
        tool_proxy_disabled_reason=reason,
    )


def _proxy_disabled_reason(
    *,
    active: bool,
    kill_switch: bool,
    declared: DeclaredCapabilities,
    declares_protocol: bool,
    verified: VerifiedCapabilities,
    policy: TenantHarnessPolicy,
    authorization: RunHarnessAuthorization,
) -> str:
    if not active:
        return "Harness 已停用"
    if kill_switch:
        return "平台已启用全局工具代理熔断"
    if not declared.tool_request_proxy or not declares_protocol:
        return "Harness 未声明 ipx-tool-proxy-v1 工具代理能力"
    if verified.verification_status != "verified":
        return verified.failure_reason or "能力验证未通过"
    if not verified.isolation_ready:
        return verified.failure_reason or "缺少文件/网络/进程隔离与资源限制"
    if not verified.tool_request_proxy:
        return "协议尚未验证支持受控工具代理"
    if not policy.allow_tool_proxy:
        return "租户策略未授权工具代理"
    if not authorization.allow_tool_proxy:
        return "本次 Run 未授权工具代理"
    return "工具代理未启用"


def harness_capability_view(
    kind: str,
    config: Mapping[str, Any] | None,
    legacy_flags: Iterable[str] = (),
    *,
    adapters: Iterable[str] = (),
    harness_enabled: bool = True,
    protocol: str | None = None,
    kill_switch: bool | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build the declared/verified/effective view served by the Harness API."""
    config = config if isinstance(config, dict) else {}
    declared = DeclaredCapabilities.from_sources(kind, config, legacy_flags, adapters=adapters)
    verified = verify_capabilities(kind, config, protocol=protocol, now=now)
    effective = resolve_effective_capabilities(
        kind=kind,
        declared=declared,
        verified=verified,
        harness_enabled=harness_enabled,
        kill_switch=global_tool_proxy_kill_switch() if kill_switch is None else kill_switch,
    )
    return {
        "declared": declared.as_dict(),
        "verified": verified.as_dict(),
        "effective": effective.as_dict(),
    }


def adapter_declared_flags(adapter: Any) -> list[str]:
    """Legacy capability names an adapter declares by default."""
    capabilities = getattr(adapter, "capabilities", None)
    if isinstance(capabilities, HarnessCapabilities):
        return [name for name, enabled in capabilities.as_dict().items() if enabled]
    return []

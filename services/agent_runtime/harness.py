"""Harness selection and adapter boundary.

A Harness is the execution framework around an Agent loop. Two adapter
families exist:

* ``native`` — the built-in Python planner/executor loop;
* external — a command registered in Harness Center that is executed as a
  subprocess (``ipx-jsonl`` or ACP). The process contract lives in
  :mod:`services.agent_runtime.external`; this module only resolves and
  validates the configured Harness.

Resolution happens before a Run is created so an unavailable Harness fails
with a clear error instead of leaving a Run that can never execute.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from typing import Any

from services.model_gateway.client import ChatClient
from services.model_gateway.planner import planner_for

NATIVE_KIND = "native"

#: Legacy capability names stored in ``harness_capabilities``. They are a
#: *declaration* only and never authorize execution on their own.
LEGACY_CAPABILITY_FLAGS = (
    "streaming",
    "interrupt",
    "resume",
    "tools",
    "usage_reporting",
    "approval",
    "heartbeat",
    "checkpoint",
    "sandbox",
)

#: Protocol versions a Harness may declare support for.
SUPPORTED_PROTOCOL_VERSIONS = ("ipx-jsonl-v1", "acp-v1", "ipx-tool-proxy-v1")


class HarnessUnavailable(RuntimeError):
    """The configured Harness cannot execute in this deployment."""


@dataclass(frozen=True)
class HarnessConfig:
    harness_id: str | None
    kind: str
    name: str
    enabled: bool
    model_profile_id: str | None
    capabilities: tuple[str, ...]
    config: dict[str, Any]
    adapter: "HarnessAdapter"


@dataclass(frozen=True)
class HarnessCapabilities:
    """What a Harness *declares* it can do; IPX must never pretend otherwise.

    The legacy boolean flags are the adapter's default declaration and may be
    overridden per Harness by the ``harness_capabilities`` table. The extended
    fields describe the tool-proxy boundary: they are declarations only and
    carry no authorization (see :mod:`services.agent_runtime.harness_capabilities`).
    """

    streaming: bool = False
    interrupt: bool = False
    resume: bool = False
    tools: bool = False
    usage_reporting: bool = False
    approval: bool = False
    heartbeat: bool = False
    checkpoint: bool = False
    sandbox: bool = False
    # Extended declared capabilities for the tool-proxy contract.
    tool_proxy_protocols: tuple[str, ...] = ()
    native_tools_disabled: bool = False
    tool_request_proxy: bool = False
    tool_result_input: bool = False
    approval_wait: bool = False
    supported_protocol_versions: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, bool]:
        """Legacy capability registry view; unchanged for old clients."""
        return {name: bool(getattr(self, name)) for name in LEGACY_CAPABILITY_FLAGS}

    def declared_dict(self) -> dict[str, Any]:
        """Full declared capability view, including the extended fields."""
        declared: dict[str, Any] = self.as_dict()
        declared.update({
            "tool_proxy_protocols": list(self.tool_proxy_protocols),
            "native_tools_disabled": self.native_tools_disabled,
            "tool_request_proxy": self.tool_request_proxy,
            "tool_result_input": self.tool_result_input,
            "approval_wait": self.approval_wait,
            "supported_protocol_versions": list(self.supported_protocol_versions),
        })
        return declared


class HarnessAdapter:
    """Base for all adapters; subclasses declare ``kind`` and ``capabilities``.

    ``health_check`` is a cheap synchronous probe so an unavailable Harness
    fails with a clear error instead of leaving a Run that can never execute.
    """

    kind = NATIVE_KIND
    capabilities = HarnessCapabilities()

    def planner(
        self,
        db,
        tenant_id: str,
        tools: list[dict[str, Any]],
        max_steps: int,
        run_id: str | None = None,
        client: ChatClient | None = None,
        on_reasoning=None,
        system_prompt: str = "",
        on_diagnostic=None,
    ):
        """Return the planning function used by the native execution loop.

        External adapters can return a different planner (or, once their own
        loop lands, stop using this method). The rest of the run lifecycle
        stays shared.
        """
        return planner_for(
            db, tenant_id, tools, max_steps=max_steps, run_id=run_id,
            client=client, on_reasoning=on_reasoning, system_prompt=system_prompt,
            on_diagnostic=on_diagnostic,
        )

    def health_check(self, config: dict[str, Any] | None = None) -> dict[str, Any]:
        """Synchronous availability probe; never raises for an unavailable Harness."""
        return {
            "ok": True,
            "message": "native loop is always available",
            "capabilities": self.capabilities.as_dict(),
        }


class NativeHarness(HarnessAdapter):
    kind = NATIVE_KIND
    capabilities = HarnessCapabilities(
        streaming=True, interrupt=True, resume=True, tools=True,
        usage_reporting=True, approval=True, checkpoint=True, sandbox=True,
    )


class ExternalHarness(HarnessAdapter):
    """A Harness executed as an external subprocess (``ipx-jsonl`` or ``acp``)."""

    kind = "external"
    default_protocol = "ipx-jsonl"
    capabilities = HarnessCapabilities(
        streaming=True, interrupt=True, resume=False, tools=True,
        usage_reporting=True, approval=False, heartbeat=False,
        checkpoint=False, sandbox=False,
    )

    def __init__(self, protocol: str | None = None, *, capabilities: HarnessCapabilities | None = None):
        self.protocol = protocol or self.default_protocol
        if capabilities is not None:
            self.capabilities = capabilities

    def health_check(self, config: dict[str, Any] | None = None) -> dict[str, Any]:
        base = self.capabilities.as_dict()
        config = config if isinstance(config, dict) else {}
        command = config.get("command")
        if not isinstance(command, list) or not command:
            return {"ok": False, "message": "未配置可执行命令（config.command）", "capabilities": base}
        executable = shutil.which(command[0])
        if not executable:
            return {"ok": False, "message": f"命令不可用: {command[0]}", "capabilities": base}
        return {"ok": True, "message": f"命令可用: {executable}", "capabilities": base}


class AcpHarness(ExternalHarness):
    """Standard ACP agent, spoken over the minimal JSON-RPC sequence.

    Capabilities follow what ``external.py`` actually implements, not what the
    protocol offers on paper: ``session/request_permission`` is answered with
    ``cancelled`` (the platform approval gate is never consulted), a run opens a
    new session every time (nothing to resume), no checkpoint is persisted, and
    isolation is a working directory plus an environment allowlist.
    """

    kind = "acp"
    default_protocol = "acp"
    capabilities = HarnessCapabilities(
        streaming=True, interrupt=True, resume=False, tools=True,
        usage_reporting=True, approval=False, heartbeat=False,
        checkpoint=False, sandbox=False,
    )


class ClaudeHarness(ExternalHarness):
    """Claude Code CLI, bridged through a protocol wrapper command.

    The bridge speaks ``ipx-jsonl``: one process per run, no session handshake,
    so resume/approval/checkpoint/heartbeat must not be advertised.
    """

    kind = "claude"
    default_protocol = "ipx-jsonl"
    capabilities = HarnessCapabilities(
        streaming=True, interrupt=True, resume=False, tools=True,
        usage_reporting=True, approval=False, heartbeat=False,
        checkpoint=False, sandbox=False,
    )


class CodexHarness(ExternalHarness):
    """Codex CLI, bridged through a protocol wrapper command."""

    kind = "codex"
    default_protocol = "ipx-jsonl"
    capabilities = HarnessCapabilities(
        streaming=True, interrupt=True, resume=False, tools=True,
        usage_reporting=True, approval=False, heartbeat=False,
        checkpoint=False, sandbox=False,
    )


class OpenCodeHarness(ExternalHarness):
    """OpenCode CLI, bridged through a protocol wrapper command."""

    kind = "opencode"
    default_protocol = "ipx-jsonl"
    capabilities = HarnessCapabilities(
        streaming=True, interrupt=True, resume=False, tools=True,
        usage_reporting=True, approval=False, heartbeat=False,
        checkpoint=False, sandbox=False,
    )


_ADAPTERS: dict[str, type[HarnessAdapter]] = {
    NATIVE_KIND: NativeHarness,
    "acp": AcpHarness,
    "claude": ClaudeHarness,
    "codex": CodexHarness,
    "opencode": OpenCodeHarness,
}


def adapter_for(kind: str, config: dict[str, Any] | None = None) -> HarnessAdapter:
    """Return the adapter for a Harness kind and its instance configuration."""
    normalized = (kind or NATIVE_KIND).strip().lower()
    if normalized == NATIVE_KIND:
        return NativeHarness()
    config = config if isinstance(config, dict) else {}
    command = config.get("command")
    if not isinstance(command, list) or not command or not all(
        isinstance(item, str) and item and "\x00" not in item for item in command
    ):
        raise HarnessUnavailable(
            f"Harness '{normalized}' 尚未配置可执行命令（config.command）。"
        )
    adapter_cls = _ADAPTERS.get(normalized, ExternalHarness)
    if normalized == "acp":
        protocol = "acp"
    else:
        protocol = str(config.get("protocol") or adapter_cls.default_protocol).strip().lower()
    if protocol not in {"ipx-jsonl", "acp"}:
        raise HarnessUnavailable(
            f"Harness '{normalized}' 的协议配置无效：{protocol}；只支持 ipx-jsonl 或 acp。"
        )
    return adapter_cls(protocol=protocol)


def _config_value(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def resolve_harness(db, tenant_id: str, agent_id: str) -> HarnessConfig:
    row = db.execute(
        "SELECT a.harness_id, a.model_profile_id, "
        "h.kind AS harness_kind, h.name AS harness_name, h.enabled AS harness_enabled, "
        "h.config_json AS harness_config_json, "
        "h.default_model_profile_id AS harness_model_profile_id "
        "FROM agent_definitions a "
        "LEFT JOIN harnesses h ON h.id=a.harness_id AND h.tenant_id=a.tenant_id "
        "WHERE a.id=? AND a.tenant_id=?",
        (agent_id, tenant_id),
    ).fetchone()
    if not row:
        raise HarnessUnavailable("Agent not found")
    kind = (row["harness_kind"] or NATIVE_KIND).strip().lower()
    if row["harness_id"] and not row["harness_enabled"]:
        raise HarnessUnavailable("该 Agent 绑定的 Harness 已停用，请先在 Harness Center 启用。")
    config = _config_value(row["harness_config_json"])
    adapter = adapter_for(kind, config)
    capabilities: tuple[str, ...] = ()
    if row["harness_id"]:
        capabilities = tuple(
            item["capability"]
            for item in db.execute(
                "SELECT capability FROM harness_capabilities "
                "WHERE tenant_id=? AND harness_id=? AND enabled ORDER BY capability",
                (tenant_id, row["harness_id"]),
            ).fetchall()
        )
    if not capabilities:
        # 未在 harness_capabilities 表配置时，回退到 adapter 的默认能力声明。
        capabilities = tuple(
            name for name, enabled in adapter.capabilities.as_dict().items() if enabled
        )
    return HarnessConfig(
        harness_id=str(row["harness_id"]) if row["harness_id"] else None,
        kind=kind,
        name=row["harness_name"] or "Native Loop",
        enabled=True if not row["harness_id"] else bool(row["harness_enabled"]),
        model_profile_id=str(row["model_profile_id"] or row["harness_model_profile_id"] or "") or None,
        capabilities=capabilities,
        config=config,
        adapter=adapter,
    )

"""Builtin external Agent runtime plugin.

Claude, Codex, OpenCode and ACP are all the same capability: an agent that owns
its own loop in a subprocess. The plugin implements ``AgentRuntimePort`` by
forwarding to :func:`services.agent_runtime.external.run_external_harness` and
emitting ``harness_started`` before the process starts, so the facade no longer
branches on the Harness kind.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping

from services.agent_runtime.external import ExternalResult, run_external_harness
from services.agent_runtime.tool_proxy import ToolRequest, ToolResponse
from services.harness_kernel import (
    Capability,
    CapabilityType,
    PluginManifest,
    PluginTrust,
    RunRequest,
)

PLUGIN_KEY = "ipx.agent.external"

MANIFEST = PluginManifest(
    key=PLUGIN_KEY,
    name="External Harness Runtime",
    version="1.0.0",
    trust=PluginTrust.BUILTIN,
    capabilities=(Capability(CapabilityType.AGENT, "external-runtime"),),
    config_schema={
        "type": "object",
        "properties": {
            "command": {"type": "array", "items": {"type": "string"}},
            "protocol": {"type": "string", "enum": ["ipx-jsonl", "acp"]},
        },
    },
    permissions=("tool:execute",),
    description="Runs a Harness subprocess that owns its own agent loop.",
)

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ExternalAgentRuntime:
    """One external Harness process scoped to a run and its workspace."""

    config: Mapping[str, Any]
    kind: str
    workspace_dir: str
    agent_id: str
    tool_handler: Callable[[ToolRequest, bool], Awaitable[ToolResponse]] | None = None

    async def execute(self, request: RunRequest, emit: EventEmitter) -> ExternalResult:
        """Run one turn; ``emit`` receives the shared internal event dicts."""
        await emit({
            "type": "harness_started",
            "run_id": str(request.metadata.get("run_id") or ""),
            "harness_id": request.metadata.get("harness_id"),
            "harness_kind": request.metadata.get("harness_kind") or self.kind,
            "protocol": request.metadata.get("protocol") or "ipx-jsonl",
        })
        return await run_external_harness(
            config=dict(self.config),
            kind=self.kind,
            workspace_dir=self.workspace_dir,
            question=request.question,
            run_id=str(request.metadata.get("run_id") or ""),
            tenant_id=request.tenant_id,
            agent_id=self.agent_id,
            permission_mode=request.permission_mode,
            emit=emit,
            # G17：IPX 技能注入外部 Harness（渲染好的技能段落）。
            skills_text=str(request.metadata.get("skills_text") or ""),
            tool_handler=self.tool_handler,
        )


def assemble(
    *,
    config: Mapping[str, Any],
    kind: str,
    workspace_dir: str,
    agent_id: str,
    tool_handler: Callable[[ToolRequest, bool], Awaitable[ToolResponse]] | None = None,
) -> ExternalAgentRuntime:
    return ExternalAgentRuntime(
        config=config, kind=kind, workspace_dir=workspace_dir, agent_id=agent_id,
        tool_handler=tool_handler,
    )

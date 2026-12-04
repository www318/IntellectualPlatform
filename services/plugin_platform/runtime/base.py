"""运行时协议与共享数据类型。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Protocol, runtime_checkable


class RuntimeUnavailable(RuntimeError):
    """运行时不可用（容器运行时未启用 / docker 缺失等）。"""


@dataclass(slots=True)
class Instance:
    """一个活动的插件运行实例。"""

    id: str
    plugin_id: str
    version_id: str
    mode: str                      # process | container
    state: str                     # starting|ready|degraded|stopping|stopped|error|backoff
    socket_path: str
    pid: int | None = None
    container_id: str | None = None
    plugin_key: str = ""
    plugin_version: str = ""
    restarts: int = 0
    last_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "plugin_id": self.plugin_id,
            "version_id": self.version_id,
            "mode": self.mode,
            "state": self.state,
            "socket_path": self.socket_path,
            "pid": self.pid,
            "container_id": self.container_id,
            "plugin_key": self.plugin_key,
            "plugin_version": self.plugin_version,
            "restarts": self.restarts,
            "last_error": self.last_error,
        }


@dataclass(frozen=True, slots=True)
class Health:
    ready: bool
    latency_ms: float = 0.0
    error: str = ""
    tools: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "latency_ms": self.latency_ms,
            "error": self.error,
            "tools": list(self.tools),
        }


@runtime_checkable
class RuntimeProtocol(Protocol):
    """进程与容器运行时共同遵守的最小面。"""

    mode: str

    async def start(
        self, spec: Any, *, config: Mapping[str, Any], instance_dir: Path,
        secrets: Mapping[str, str],
    ) -> Instance: ...

    async def stop(self, instance: Instance, *, timeout: float = 10.0) -> None: ...

    async def health(self, instance: Instance) -> Health: ...

    async def call(
        self, instance: Instance, method: str, params: Mapping[str, Any], *,
        timeout: float = 10.0,
    ) -> Mapping[str, Any]: ...


#: RPC 方法面（与 packages/plugin_spec.rpc.RPC_METHODS 一致）。
HELLO = "plugin.hello"
HEALTH = "plugin.health"
LIST_TOOLS = "plugin.list_tools"
CALL_TOOL = "plugin.call_tool"
INVOKE_HOOK = "plugin.invoke_hook"


@dataclass(slots=True)
class CallContext:
    """宿主生成的调用上下文；插件侧只读，不参与鉴权判定。"""

    tenant_id: str
    actor: str
    run_id: str = ""
    trace_id: str = ""
    deadline_ms: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "tenant_id": self.tenant_id,
            "actor": self.actor,
            "run_id": self.run_id,
            "trace_id": self.trace_id,
            "deadline_ms": self.deadline_ms,
        }
        payload.update(self.extra)
        return payload

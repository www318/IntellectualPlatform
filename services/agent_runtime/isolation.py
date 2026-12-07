"""Execution isolation boundary for external Harnesses.

This is the *first* security boundary around a Harness process. The second one
is authorization (the tool proxy, HARNESS-05): a Harness that asks IPX to run a
tool must pass approval and Files Scope. Isolation answers a different
question: what can the process do on its own, without ever asking IPX?

A provider is responsible for a real OS-level boundary:

* filesystem — the process cannot read or write outside the Agent workspace;
* network — outbound connections are denied unless explicitly allowed;
* process — forked children cannot escape or outlive the sandbox;
* credentials — host secrets are unreachable, not merely unset;
* resource limits — CPU, memory, PID count and output are capped.

The platform never assumes any of this. Until a provider *proves* all five
dimensions with counter-evidence tests, :class:`UnsupportedIsolationProvider`
reports ``supported=False`` and the capabilities layer keeps every isolation
flag ``False``. ``cwd`` plus an environment allowlist is not a sandbox and is
never reported as one.

The supervisor still owns the process lifecycle. When no isolation provider is
available it runs the process in an explicit ``unmanaged`` mode — the previous
behaviour (workspace cwd, environment allowlist, new session, process-group
termination) — so message-only external Harnesses keep working while tool
execution stays fail-closed at the capability layer.
"""
from __future__ import annotations

import asyncio
import os
import signal
import sys
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

#: Environment variable selecting an isolation provider (``auto`` by default).
ISOLATION_PROVIDER_ENV = "IPX_HARNESS_ISOLATION_PROVIDER"
#: Global switch forcing every external Harness to require real isolation.
REQUIRE_ISOLATION_ENV = "IPX_HARNESS_REQUIRE_ISOLATION"

_TRUTHY = frozenset({"1", "true", "yes", "on"})

#: Harness config values for ``execution_isolation``.
ISOLATION_MODES = ("compat", "required")

TERMINATE_GRACE_SECONDS = 3
LINE_LIMIT = 2 * 1024 * 1024

UNSUPPORTED_REASON = (
    "当前部署未启用可验证的隔离 Provider；工作目录与环境变量白名单不构成"
    "文件/网络/进程/凭证隔离（HARNESS-03 真实 OS 隔离尚未交付）"
)


class IsolationError(RuntimeError):
    """Base error for the isolation boundary."""


class IsolationUnavailable(IsolationError):
    """The selected provider cannot enforce the requested boundary."""


@dataclass(frozen=True)
class IsolationLimits:
    """Limits a provider must enforce; never enforced by the unmanaged path."""

    cpu_seconds: int = 600
    memory_mb: int = 2048
    max_processes: int = 128
    max_output_bytes: int = 64 * 1024 * 1024

    def as_dict(self) -> dict[str, int]:
        return {
            "cpu_seconds": self.cpu_seconds,
            "memory_mb": self.memory_mb,
            "max_processes": self.max_processes,
            "max_output_bytes": self.max_output_bytes,
        }


@dataclass(frozen=True)
class SandboxSpec:
    """Everything a provider needs to prepare one isolated process."""

    workspace_dir: str
    env: Mapping[str, str] = field(default_factory=dict)
    limits: IsolationLimits = field(default_factory=IsolationLimits)


@dataclass(frozen=True)
class IsolationProbe:
    """A provider's honest report about what it can enforce.

    ``supported`` is the provider's claim; ``ready`` additionally requires all
    five dimensions. Consumers must gate on ``ready`` so a partially implemented
    provider can never unlock anything.
    """

    provider: str = "unsupported"
    supported: bool = False
    filesystem: bool = False
    network: bool = False
    process: bool = False
    credentials: bool = False
    resource_limits: bool = False
    #: ``none`` / ``per_process`` (rlimits) / ``cgroup_tree`` (whole tree).
    limits_scope: str = "none"
    source: str = "server:isolation_probe"
    reason: str = ""

    @property
    def ready(self) -> bool:
        return bool(
            self.supported
            and self.filesystem
            and self.network
            and self.process
            and self.credentials
            and self.resource_limits
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "supported": self.supported,
            "ready": self.ready,
            "filesystem": self.filesystem,
            "network": self.network,
            "process": self.process,
            "credentials": self.credentials,
            "resource_limits": self.resource_limits,
            "limits_scope": self.limits_scope,
            "source": self.source,
            "reason": self.reason,
        }


@dataclass
class SandboxHandle:
    """One supervised process plus the provider state needed to clean it up."""

    process: asyncio.subprocess.Process
    provider: str
    mode: str
    isolated: bool
    prepared: Any = None
    cleaned: bool = False


@runtime_checkable
class IsolationProvider(Protocol):
    """Provider contract: probe, prepare, spawn, inspect, terminate, cleanup.

    A provider must implement the full lifecycle. ``spawn`` receives the object
    returned by ``prepare``; if spawning fails it must release anything
    ``prepare`` acquired before re-raising.
    """

    name: str

    def probe(self) -> IsolationProbe:
        """Report what this deployment can enforce, without running anything."""

    async def prepare(self, spec: SandboxSpec) -> Any:
        """Build provider-specific state for one run."""

    async def spawn(
        self,
        prepared: Any,
        command: Sequence[str],
        *,
        stdin: Any,
        stdout: Any,
        stderr: Any,
        limit: int,
    ) -> asyncio.subprocess.Process:
        """Start the process inside the boundary."""

    async def inspect(self, handle: SandboxHandle) -> dict[str, Any]:
        """Return the observed isolation status of a running process."""

    async def terminate(self, handle: SandboxHandle) -> None:
        """Stop the process and all of its children; idempotent."""

    async def cleanup(self, handle: SandboxHandle) -> None:
        """Release provider resources after the process is gone; idempotent."""


class UnsupportedIsolationProvider:
    """The honest default: this deployment has no OS-level isolation.

    It deliberately cannot spawn. The supervisor falls back to an explicit
    ``unmanaged`` process, and the capability layer keeps reporting
    ``unsupported`` so nothing isolation-dependent can be authorized.
    """

    name = "unsupported"

    def __init__(self, reason: str = UNSUPPORTED_REASON):
        self.reason = reason

    def probe(self) -> IsolationProbe:
        return IsolationProbe(provider=self.name, supported=False, reason=self.reason)

    async def prepare(self, spec: SandboxSpec) -> Any:
        raise IsolationUnavailable(self.reason)

    async def spawn(self, prepared: Any, command: Sequence[str], **_: Any) -> asyncio.subprocess.Process:
        raise IsolationUnavailable(self.reason)

    async def inspect(self, handle: SandboxHandle) -> dict[str, Any]:
        return self.status()

    async def terminate(self, handle: SandboxHandle) -> None:
        return None

    async def cleanup(self, handle: SandboxHandle) -> None:
        return None

    def status(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "mode": "unmanaged",
            "isolated": False,
            "probe": self.probe().as_dict(),
        }


_PROVIDER_FACTORIES: dict[str, Any] = {
    "unsupported": UnsupportedIsolationProvider,
    "none": UnsupportedIsolationProvider,
}


def isolation_required(
    config: Mapping[str, Any] | None = None,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Whether this Harness must run inside real isolation.

    ``execution_isolation=required`` is a per-Harness admin decision; the
    environment switch forces it for every external Harness in a deployment.
    """
    env = os.environ if environ is None else environ
    forced = str(env.get(REQUIRE_ISOLATION_ENV, "")).strip().lower() in _TRUTHY
    mode = str((config or {}).get("execution_isolation") or "compat").strip().lower()
    return forced or mode == "required"


def select_isolation_provider(requested: str | None = None) -> IsolationProvider:
    """Resolve the configured provider; anything unknown fails closed.

    ``auto`` (the default) picks the platform provider: on Linux that is
    bubblewrap, which still has to pass its own probe before it is usable.
    """
    name = (
        requested
        if requested is not None
        else os.environ.get(ISOLATION_PROVIDER_ENV, "")
    )
    name = (name or "auto").strip().lower()
    if name in {"", "auto", "bubblewrap"}:
        if sys.platform.startswith("linux"):
            from services.agent_runtime.isolation_linux import LinuxBubblewrapProvider

            return LinuxBubblewrapProvider()
        if name == "bubblewrap":
            return UnsupportedIsolationProvider(
                "bubblewrap 只能在 Linux 上提供隔离；当前平台没有已交付的 Provider",
            )
        return UnsupportedIsolationProvider(
            "当前平台没有已交付的 OS 级隔离 Provider（Linux bubblewrap 优先）",
        )
    factory = _PROVIDER_FACTORIES.get(name)
    if factory is None:
        return UnsupportedIsolationProvider(
            f"未知的隔离 Provider：{name}；当前只注册了 unsupported",
        )
    return factory()


def probe_isolation(provider: IsolationProvider | None = None) -> IsolationProbe:
    """Probe a provider, converting any failure into an unsupported result."""
    selected = provider if provider is not None else select_isolation_provider()
    try:
        probe = selected.probe()
    except Exception as error:  # noqa: BLE001 - a probe must never crash the API
        return IsolationProbe(
            provider=str(getattr(selected, "name", "unknown")),
            supported=False,
            reason=f"隔离 Provider 探测失败：{error}"[:500],
        )
    if not isinstance(probe, IsolationProbe):
        return IsolationProbe(
            provider=str(getattr(selected, "name", "unknown")),
            supported=False,
            reason="隔离 Provider 返回了无效的探测结果",
        )
    if probe.supported and not probe.ready:
        missing = [
            label
            for label, value in (
                ("文件", probe.filesystem),
                ("网络", probe.network),
                ("进程", probe.process),
                ("凭证", probe.credentials),
                ("资源", probe.resource_limits),
            )
            if not value
        ]
        return replace(
            probe,
            supported=False,
            reason=probe.reason or f"隔离 Provider 未证明：{'、'.join(missing)}隔离",
        )
    return probe


async def terminate_process_group(process: asyncio.subprocess.Process) -> None:
    """SIGTERM then SIGKILL the process group; safe to call twice."""
    if process.returncode is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        else:
            process.terminate()
    except (ProcessLookupError, PermissionError):
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=TERMINATE_GRACE_SECONDS)
        return
    except asyncio.TimeoutError:
        pass
    except ProcessLookupError:
        return
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        else:
            process.kill()
    except (ProcessLookupError, PermissionError):
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=2)
    except asyncio.TimeoutError:
        pass


class SandboxSupervisor:
    """Owns the lifecycle of one Harness process.

    Two modes, both explicit:

    * ``isolated`` — a ready provider prepares, spawns, inspects and cleans up
      the process inside the OS boundary;
    * ``unmanaged`` — no provider is available, so the process is started with
      the historical workspace/environment/process-group behaviour. This is
      **not** isolation and is reported as such.
    """

    def __init__(
        self,
        *,
        workspace_dir: str,
        env: Mapping[str, str],
        limits: IsolationLimits | None = None,
        provider: IsolationProvider | None = None,
    ):
        self.workspace_dir = workspace_dir
        self.env = dict(env)
        self.limits = limits or IsolationLimits()
        self.provider = provider if provider is not None else select_isolation_provider()
        self.probe = probe_isolation(self.provider)

    @property
    def isolated(self) -> bool:
        return self.probe.ready

    @property
    def mode(self) -> str:
        return "isolated" if self.isolated else "unmanaged"

    def status(self) -> dict[str, Any]:
        return {
            "provider": self.probe.provider,
            "mode": self.mode,
            "isolated": self.isolated,
            "limits": self.limits.as_dict(),
            "probe": self.probe.as_dict(),
        }

    async def spawn(
        self,
        command: Sequence[str],
        *,
        stdin: Any = asyncio.subprocess.PIPE,
        stdout: Any = asyncio.subprocess.PIPE,
        stderr: Any = asyncio.subprocess.PIPE,
        limit: int = LINE_LIMIT,
    ) -> SandboxHandle:
        spec = SandboxSpec(
            workspace_dir=self.workspace_dir,
            env=dict(self.env),
            limits=self.limits,
        )
        if not self.isolated:
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=self.workspace_dir,
                env=dict(self.env),
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                limit=limit,
                start_new_session=True,
            )
            return SandboxHandle(
                process=process,
                provider=self.probe.provider,
                mode="unmanaged",
                isolated=False,
            )

        prepared = await self.provider.prepare(spec)
        process = await self.provider.spawn(
            prepared,
            list(command),
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            limit=limit,
        )
        return SandboxHandle(
            process=process,
            provider=self.provider.name,
            mode="isolated",
            isolated=True,
            prepared=prepared,
        )

    async def inspect(self, handle: SandboxHandle) -> dict[str, Any]:
        if handle.isolated:
            return await self.provider.inspect(handle)
        return {
            "provider": handle.provider,
            "mode": "unmanaged",
            "isolated": False,
            "pid": handle.process.pid,
            "returncode": handle.process.returncode,
        }

    async def terminate(self, handle: SandboxHandle) -> None:
        if handle.isolated:
            await self.provider.terminate(handle)
            return
        await terminate_process_group(handle.process)

    async def cleanup(self, handle: SandboxHandle) -> None:
        if handle.cleaned:
            return
        handle.cleaned = True
        if handle.isolated:
            await self.provider.cleanup(handle)

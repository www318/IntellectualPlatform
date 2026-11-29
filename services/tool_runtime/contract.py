"""IPX Tools 的工具契约与沙箱策略（文档 §8）。

工具是「模型输出」到「真实系统副作用」的唯一通道，所以契约必须能静态审查：

* 输入 schema 必须显式声明 ``additionalProperties``，不允许隐式放行未知字段；
* 默认无网络、只读挂载，挂载点不能指向 ``/``、``/etc``、``/proc`` 这类宿主路径；
* 有副作用的工具必然需要审批，不能在契约里关掉；
* WASM 后端没有网络能力，声明 egress 也无法执行——直接拒绝，而不是静默降级。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

TOOL_NAME = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
HOSTNAME = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")

NETWORK_MODES = frozenset({"none", "egress_allowlist"})
SANDBOX_BACKENDS = frozenset({"oci", "wasm", "microvm", "none"})
FORBIDDEN_PATHS = ("/", "/etc", "/proc", "/sys", "/dev", "/boot", "/root", "/var/run")


@dataclass(frozen=True, slots=True)
class Mount:
    path: str
    read_only: bool = True

    def __post_init__(self) -> None:
        if not self.path.startswith("/"):
            raise ValueError("mount path must be absolute")
        normalized = self.path.rstrip("/") or "/"
        for forbidden in FORBIDDEN_PATHS:
            if normalized == forbidden or (forbidden != "/" and normalized.startswith(forbidden + "/")):
                raise ValueError(f"mount path {self.path} exposes host state")


@dataclass(frozen=True, slots=True)
class ToolContract:
    name: str
    input_schema: Mapping[str, Any]
    description: str = ""
    side_effects: bool = False
    risk_level: int = 0
    timeout_seconds: float = 30.0
    network: str = "none"
    allowed_hosts: tuple[str, ...] = ()
    mounts: tuple[Mount, ...] = ()
    max_memory_mb: int = 256
    max_cpu_seconds: float = 30.0

    def __post_init__(self) -> None:
        if not TOOL_NAME.match(self.name):
            raise ValueError("tool name must be lower-case and namespaced, e.g. erp.update")
        if not isinstance(self.input_schema, Mapping) or self.input_schema.get("type") != "object":
            raise ValueError("input_schema must be a JSON schema object")
        if not isinstance(self.input_schema.get("properties"), Mapping):
            raise ValueError("input_schema must declare properties")
        if self.input_schema.get("additionalProperties") is not False:
            raise ValueError("input_schema must set additionalProperties=false")
        if self.network not in NETWORK_MODES:
            raise ValueError(f"unsupported network mode: {self.network}")
        if self.network == "egress_allowlist":
            if not self.allowed_hosts:
                raise ValueError("egress_allowlist requires allowed_hosts")
            for host in self.allowed_hosts:
                if not HOSTNAME.match(host):
                    raise ValueError(f"invalid allowed host: {host}")
        elif self.allowed_hosts:
            raise ValueError("allowed_hosts is only valid with egress_allowlist")
        if not 0 < self.timeout_seconds <= 3600:
            raise ValueError("timeout_seconds must be within 0..3600")
        if not 16 <= self.max_memory_mb <= 4096:
            raise ValueError("max_memory_mb must be within 16..4096")
        if not 0 < self.max_cpu_seconds <= 600:
            raise ValueError("max_cpu_seconds must be within 0..600")
        if not 0 <= self.risk_level <= 3:
            raise ValueError("risk_level must be within 0..3")

    @property
    def requires_approval(self) -> bool:
        return self.side_effects

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": dict(self.input_schema),
            "side_effects": self.side_effects,
            "risk_level": self.risk_level,
            "timeout_seconds": self.timeout_seconds,
            "network": self.network,
            "allowed_hosts": list(self.allowed_hosts),
            "mounts": [{"path": mount.path, "read_only": mount.read_only} for mount in self.mounts],
            "max_memory_mb": self.max_memory_mb,
            "max_cpu_seconds": self.max_cpu_seconds,
        }


@dataclass(frozen=True, slots=True)
class SandboxPolicy:
    backend: str = "oci"
    read_only_root: bool = True
    network: str = "none"
    memory_mb: int = 256
    cpu_seconds: float = 30.0
    env_allowlist: tuple[str, ...] = ()
    mounts: tuple[Mount, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "read_only_root": self.read_only_root,
            "network": self.network,
            "memory_mb": self.memory_mb,
            "cpu_seconds": self.cpu_seconds,
            "env_allowlist": list(self.env_allowlist),
            "mounts": [{"path": mount.path, "read_only": mount.read_only} for mount in self.mounts],
        }


def plan_execution(contract: ToolContract, *, backend: str = "oci") -> SandboxPolicy:
    """把契约翻译成隔离参数；不支持的组合在这里失败，而不是在生产上降级。"""
    if backend not in SANDBOX_BACKENDS:
        raise ValueError(f"unsupported sandbox backend: {backend}")
    if backend == "none":
        raise ValueError("backend 'none' is never allowed for tool execution")
    if backend == "wasm" and contract.network != "none":
        raise ValueError("wasm tools cannot use egress; remove network access from the contract")
    return SandboxPolicy(
        backend=backend,
        read_only_root=True,
        network=contract.network,
        memory_mb=contract.max_memory_mb,
        cpu_seconds=contract.max_cpu_seconds,
        mounts=contract.mounts,
    )

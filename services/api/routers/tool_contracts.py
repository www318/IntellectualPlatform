"""IPX Tools：工具契约校验（docs/project.md §8）。

Studio 保存工具前先过一遍契约校验：schema 是否闭合、挂载是否越过宿主目录、
声明的网络能力在目标沙箱后端是否可实现。校验通过后返回运行时真正会用的
隔离参数，避免「界面上配的」和「执行时用的」不一致。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services.api.security import current_user
from services.tool_runtime import Mount, ToolContract, plan_execution

router = APIRouter()


class ContractMountView(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str
    read_only: bool


class ToolContractView(BaseModel):
    """``ToolContract.to_dict()``."""

    model_config = ConfigDict(extra="allow")

    name: str
    description: str
    input_schema: dict[str, Any]
    side_effects: bool
    risk_level: int
    timeout_seconds: float
    network: str
    allowed_hosts: list[str]
    mounts: list[ContractMountView]
    max_memory_mb: int
    max_cpu_seconds: float


class SandboxPolicyView(BaseModel):
    """``SandboxPolicy.to_dict()``."""

    model_config = ConfigDict(extra="allow")

    backend: str
    read_only_root: bool
    network: str
    memory_mb: int
    cpu_seconds: float
    env_allowlist: list[str]
    mounts: list[ContractMountView]


class ToolContractValidationResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    contract: ToolContractView
    sandbox: SandboxPolicyView
    requires_approval: bool


class MountBody(BaseModel):
    path: str = Field(min_length=1, max_length=512)
    read_only: bool = True


class ContractBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    input_schema: dict
    description: str = Field(default="", max_length=2000)
    side_effects: bool = False
    risk_level: int = Field(default=0, ge=0, le=3)
    timeout_seconds: float = Field(default=30.0, gt=0, le=3600)
    network: Literal["none", "egress_allowlist"] = "none"
    allowed_hosts: list[str] = Field(default_factory=list, max_length=20)
    mounts: list[MountBody] = Field(default_factory=list, max_length=10)
    max_memory_mb: int = Field(default=256, ge=16, le=4096)
    max_cpu_seconds: float = Field(default=30.0, gt=0, le=600)
    backend: Literal["oci", "wasm", "microvm"] = "oci"


@router.post("/api/tools/contracts/validate", response_model=ToolContractValidationResult, response_model_exclude_unset=True)
def validate_tool_contract(body: ContractBody, auth=Depends(current_user)):
    try:
        contract = ToolContract(
            name=body.name,
            input_schema=body.input_schema,
            description=body.description,
            side_effects=body.side_effects,
            risk_level=body.risk_level,
            timeout_seconds=body.timeout_seconds,
            network=body.network,
            allowed_hosts=tuple(body.allowed_hosts),
            mounts=tuple(Mount(path=mount.path, read_only=mount.read_only) for mount in body.mounts),
            max_memory_mb=body.max_memory_mb,
            max_cpu_seconds=body.max_cpu_seconds,
        )
        sandbox = plan_execution(contract, backend=body.backend)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

    return {
        "contract": contract.to_dict(),
        "sandbox": sandbox.to_dict(),
        "requires_approval": contract.requires_approval,
    }

"""Harness 内核的稳定数据契约（纯 stdlib）。

原位于 ``services.harness_kernel.contracts`` / ``versioning``；下沉到 packages
后，插件包规范适配器与内核共享同一份 PluginManifest / Capability / 版本范围
定义，类对象保持同一身份。services 侧保留同名模块作为 re-export。
"""
from __future__ import annotations

from packages.harness_contracts.contracts import (
    EVENT_TYPES,
    PERMISSION_MODES,
    RISK_LEVELS,
    STEP_STATUSES,
    Answer,
    Capability,
    CapabilityType,
    Citation,
    ContractError,
    Evidence,
    LifecycleScope,
    ModelResult,
    PluginManifest,
    PluginTrust,
    Requirement,
    RunEvent,
    RunRequest,
    RunState,
    Step,
    StepOutcome,
    ToolSpec,
)
from packages.harness_contracts.versioning import (
    Version,
    VersionError,
    parse_version,
    satisfies,
    validate_range,
)

__all__ = [
    "Answer",
    "Capability",
    "CapabilityType",
    "Citation",
    "ContractError",
    "EVENT_TYPES",
    "Evidence",
    "LifecycleScope",
    "ModelResult",
    "PERMISSION_MODES",
    "PluginManifest",
    "PluginTrust",
    "RISK_LEVELS",
    "Requirement",
    "RunEvent",
    "RunRequest",
    "RunState",
    "STEP_STATUSES",
    "Step",
    "StepOutcome",
    "ToolSpec",
    "Version",
    "VersionError",
    "parse_version",
    "satisfies",
    "validate_range",
]

"""Stable contracts of the Harness kernel — compatibility re-export.

The implementation moved to :mod:`packages.harness_contracts.contracts` so that
``packages.plugin_spec.adapters`` no longer has to import from ``services``.
This module keeps the historical import path and object identity (the classes
imported here are the very same objects re-exported from the package).
"""
from __future__ import annotations

from packages.harness_contracts.contracts import (
    _IDENT,
    _PERMISSION,
    _SEMVER,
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
    _check_range,
    _ident,
    _mapping,
    _pair,
    _requirements,
    _text,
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
]

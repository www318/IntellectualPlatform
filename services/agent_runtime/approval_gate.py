"""Canonical approval snapshots and risk decisions used by MCP dispatch."""
from __future__ import annotations

import hashlib
import json

RISK_LEVELS = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}


def canonical_arguments(arguments: dict) -> str:
    return json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def snapshot_digest(tenant_id: str, user_id: str, agent_id: str, tool_id: str, tool_name: str, arguments: dict) -> str:
    snapshot = {"tenant_id": tenant_id, "user_id": user_id, "agent_id": agent_id, "tool_id": tool_id, "tool_name": tool_name, "arguments": arguments}
    return hashlib.sha256(canonical_arguments(snapshot).encode()).hexdigest()


def needs_approval(risk_level: str, binding_requires_approval: bool) -> bool:
    if risk_level not in RISK_LEVELS:
        raise ValueError("Unknown tool risk level")
    return risk_level in {"HIGH", "CRITICAL"} or binding_requires_approval

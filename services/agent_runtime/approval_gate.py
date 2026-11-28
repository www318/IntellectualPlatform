"""Canonical approval snapshots and risk decisions used by MCP dispatch."""
from __future__ import annotations

import hashlib
import json

RISK_LEVELS = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}


def canonical_arguments(arguments: dict) -> str:
    return json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def snapshot_digest(tenant_id: str, user_id: str, agent_id: str, tool_id: str, tool_name: str, arguments: dict) -> str:
    # Ids arrive as str from SQLite and as uuid.UUID from PostgreSQL rows, so
    # they are normalised here: the digest is compared between the request and
    # the approval decision, and both sides must serialise identically.
    snapshot = {
        "tenant_id": str(tenant_id), "user_id": str(user_id), "agent_id": str(agent_id),
        "tool_id": str(tool_id), "tool_name": str(tool_name), "arguments": arguments,
    }
    return hashlib.sha256(canonical_arguments(snapshot).encode()).hexdigest()


def needs_approval(risk_level: str, binding_requires_approval: bool) -> bool:
    if risk_level not in RISK_LEVELS:
        raise ValueError("Unknown tool risk level")
    return risk_level in {"HIGH", "CRITICAL"} or binding_requires_approval

"""Team Version generation and binding.

Creates immutable team configuration snapshots. Once a TeamVersion is created,
it is never modified. Team Run binds to a specific TeamVersion at creation.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from typing import Any

from .models import TeamMemberBinding, TeamPolicy, TeamVersion

logger = logging.getLogger("ipx.team.versioning")


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)


def _config_hash(config: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(config).encode("utf-8")).hexdigest()


class VersionConflict(Exception):
    """Same config_hash already exists with different version_number."""


def create_team_version(
    db,
    *,
    tenant_id: str,
    team_id: str,
    members: list[dict[str, Any]],
    policy: dict[str, Any],
    created_by: str = "",
) -> dict[str, Any]:
    """Create a new immutable TeamVersion.

    Validates that all agent_version_ids exist and belong to the same tenant.
    Returns the created version as a dict.
    """
    # Validate members
    bindings = []
    for m in members:
        agent_id = str(m.get("agent_id") or "")
        agent_version_id = str(m.get("agent_version_id") or "")
        if not agent_id or not agent_version_id:
            raise ValueError("member must have agent_id and agent_version_id")

        # Verify agent_version exists and belongs to tenant
        row = db.execute(
            "SELECT id FROM agent_versions WHERE id=? AND tenant_id=?",
            (agent_version_id, tenant_id),
        ).fetchone()
        if row is None:
            raise ValueError(f"agent_version {agent_version_id} not found in tenant {tenant_id}")

        bindings.append(TeamMemberBinding(
            agent_id=agent_id,
            agent_version_id=agent_version_id,
            role=str(m.get("role") or "member"),
            execution_order=int(m.get("execution_order") or 0),
            config_override=dict(m.get("config_override") or {}),
        ))

    # Check for duplicate agents
    seen = set()
    for b in bindings:
        if b.agent_id in seen:
            raise ValueError(f"duplicate agent_id: {b.agent_id}")
        seen.add(b.agent_id)

    # Build policy
    team_policy = TeamPolicy(
        max_children=int(policy.get("max_children") or 10),
        max_concurrent_children=int(policy.get("max_concurrent_children") or 4),
        max_total_runs=int(policy.get("max_total_runs") or 20),
        max_depth=int(policy.get("max_depth") or 3),
        max_token_budget=int(policy.get("max_token_budget") or 500_000),
        max_cost_budget_usd=float(policy.get("max_cost_budget_usd") or 50.0),
        max_execution_seconds=int(policy.get("max_execution_seconds") or 3600),
        allowed_agents=tuple(policy.get("allowed_agents") or ()),
        denied_agents=tuple(policy.get("denied_agents") or ()),
        allowed_tools=tuple(policy.get("allowed_tools") or ()),
        denied_tools=tuple(policy.get("denied_tools") or ()),
        max_risk_level=str(policy.get("max_risk_level") or "MEDIUM"),
        require_approval=bool(policy.get("require_approval", True)),
    )

    # Compute snapshot and hash
    snapshot = {
        "team_id": team_id,
        "members": [b.to_dict() for b in sorted(bindings, key=lambda x: x.execution_order)],
        "policy": team_policy.to_dict(),
    }
    config_hash = _config_hash(snapshot)

    # Get next version number
    row = db.execute(
        "SELECT COALESCE(MAX(version_number), 0) AS max_ver FROM agent_team_versions "
        "WHERE tenant_id=? AND team_id=?",
        (tenant_id, team_id),
    ).fetchone()
    version_number = int(row["max_ver"]) + 1

    # Check if identical config already exists
    existing = db.execute(
        "SELECT id, version_number FROM agent_team_versions "
        "WHERE tenant_id=? AND team_id=? AND config_hash=?",
        (tenant_id, team_id, config_hash),
    ).fetchone()
    if existing is not None:
        return {
            "id": str(existing["id"]),
            "team_id": team_id,
            "version_number": int(existing["version_number"]),
            "config_hash": config_hash,
            "reused": True,
        }

    # Create version
    version_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_team_versions(id,tenant_id,team_id,version_number,config_snapshot,config_hash,created_by) "
        "VALUES(?,?,?,?,?::jsonb,?,?)",
        (version_id, tenant_id, team_id, version_number, _canonical_json(snapshot), config_hash, created_by),
    )

    # Create member bindings
    for b in bindings:
        db.execute(
            "INSERT INTO agent_team_version_members("
            "id,tenant_id,team_version_id,agent_id,agent_version_id,role,execution_order,config_override) "
            "VALUES(?,?,?,?,?,?,?,?,?::jsonb)",
            (
                str(uuid.uuid4()), tenant_id, version_id, b.agent_id, b.agent_version_id,
                b.role, b.execution_order, _canonical_json(b.config_override),
            ),
        )

    return {
        "id": version_id,
        "team_id": team_id,
        "version_number": version_number,
        "config_hash": config_hash,
        "reused": False,
    }


def get_team_version(db, *, tenant_id: str, team_version_id: str) -> dict[str, Any] | None:
    """Read a TeamVersion with its member bindings."""
    row = db.execute(
        "SELECT * FROM agent_team_versions WHERE id=? AND tenant_id=?",
        (team_version_id, tenant_id),
    ).fetchone()
    if row is None:
        return None

    members = db.execute(
        "SELECT * FROM agent_team_version_members WHERE team_version_id=? AND tenant_id=? "
        "ORDER BY execution_order",
        (team_version_id, tenant_id),
    ).fetchall()

    return {
        "id": str(row["id"]),
        "team_id": str(row["team_id"]),
        "version_number": int(row["version_number"]),
        "config_snapshot": row["config_snapshot"],
        "config_hash": str(row["config_hash"]),
        "members": [dict(m) for m in members],
    }


def resolve_agent_version(db, *, tenant_id: str, agent_id: str) -> str | None:
    """Get the latest agent_version_id for an agent (for new bindings only)."""
    row = db.execute(
        "SELECT id FROM agent_versions WHERE tenant_id=? AND agent_id=? "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, agent_id),
    ).fetchone()
    return str(row["id"]) if row else None

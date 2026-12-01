"""Immutable snapshots of an Agent definition.

``agent_definitions`` and ``agent_tool_bindings`` are mutable configuration.
A Run must be able to answer "which configuration produced this result", so a
version is written whenever the effective configuration changes, and every new
Run pins one. Running the same configuration twice does not create a new
version.
"""
from __future__ import annotations

import json
import uuid
from typing import Any


def _loaded(value: Any) -> Any:
    """JSONB columns come back as text through the API connection wrapper."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _canonical(value: Any) -> str:
    return json.dumps(_loaded(value), ensure_ascii=False, sort_keys=True, default=str)


def effective_definition(db, tenant_id: str, agent_id: str) -> dict[str, Any] | None:
    agent = db.execute(
        "SELECT id,name,description,max_steps,harness_id,model_profile_id,system_prompt "
        "FROM agent_definitions WHERE id=? AND tenant_id=?",
        (agent_id, tenant_id),
    ).fetchone()
    if not agent:
        return None
    tools = db.execute(
        "SELECT t.id,t.name,t.version,b.requires_approval FROM agent_tool_bindings b "
        "JOIN tool_definitions t ON t.id=b.tool_id AND t.tenant_id=b.tenant_id "
        "WHERE b.tenant_id=? AND b.agent_id=? AND b.enabled AND t.enabled "
        "ORDER BY t.name,t.version",
        (tenant_id, agent_id),
    ).fetchall()
    tool_rows = [
        {
            "id": str(tool["id"]),
            "name": tool["name"],
            "version": tool["version"],
            "requires_approval": bool(tool["requires_approval"]),
        }
        for tool in tools
    ]
    return {
        "agent_id": str(agent["id"]),
        "name": agent["name"],
        "description": agent["description"],
        "max_steps": int(agent["max_steps"]),
        "system_prompt": agent["system_prompt"] or "",
        "harness_id": str(agent["harness_id"]) if agent["harness_id"] else None,
        "model_profile_id": str(agent["model_profile_id"]) if agent["model_profile_id"] else None,
        "tools": tool_rows,
        "policy": {
            "max_steps": int(agent["max_steps"]),
            "tools": tool_rows,
            "harness_id": str(agent["harness_id"]) if agent["harness_id"] else None,
            "model_profile_id": str(agent["model_profile_id"]) if agent["model_profile_id"] else None,
        },
    }


def ensure_agent_version(
    db,
    tenant_id: str,
    agent_id: str,
    created_by: str | None = None,
) -> dict[str, Any] | None:
    """Return the latest version, writing a new one only when config changed."""
    definition = effective_definition(db, tenant_id, agent_id)
    if definition is None:
        return None
    tool_ids = [tool["id"] for tool in definition["tools"]]
    policy = definition["policy"]
    latest = db.execute(
        "SELECT * FROM agent_versions WHERE tenant_id=? AND agent_id=? "
        "ORDER BY version DESC LIMIT 1",
        (tenant_id, agent_id),
    ).fetchone()
    if latest:
        same = (
            latest["name"] == definition["name"]
            and latest["description"] == definition["description"]
            and (latest["system_prompt"] or "") == definition["system_prompt"]
            and str(latest["harness_id"] or "") == str(definition["harness_id"] or "")
            and str(latest["model_profile_id"] or "") == str(definition["model_profile_id"] or "")
            and _canonical(latest["tool_ids_json"] or []) == _canonical(tool_ids)
            and _canonical(latest["policy_json"] or {}) == _canonical(policy)
        )
        if same:
            return {
                "id": str(latest["id"]),
                "version": int(latest["version"]),
                "definition": definition,
                "created": False,
            }
    version = (int(latest["version"]) + 1) if latest else 1
    version_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_versions"
        "(id,tenant_id,agent_id,version,name,description,system_prompt,"
        "model_profile_id,harness_id,tool_ids_json,policy_json,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            version_id, tenant_id, agent_id, version,
            definition["name"], definition["description"], definition["system_prompt"],
            definition["model_profile_id"], definition["harness_id"],
            tool_ids, policy, created_by,
        ),
    )
    return {"id": version_id, "version": version, "definition": definition, "created": True}


def run_snapshot(db, tenant_id: str, agent_id: str, created_by: str | None = None) -> dict[str, Any] | None:
    """Version + definition snapshot to store on a new ``agent_runs`` row."""
    version = ensure_agent_version(db, tenant_id, agent_id, created_by)
    if version is None:
        return None
    return {
        "agent_version_id": version["id"],
        "agent_version": version["version"],
        "definition_snapshot": {
            **version["definition"],
            "agent_version_id": version["id"],
            "agent_version": version["version"],
        },
    }


def _version_row(db, tenant_id: str, agent_id: str, version_id: str):
    return db.execute(
        "SELECT * FROM agent_versions WHERE tenant_id=? AND agent_id=? AND id=?",
        (tenant_id, agent_id, version_id),
    ).fetchone()


#: Fields compared by ``diff_versions``. JSONB columns are normalized first.
_DIFF_FIELDS = (
    "name", "description", "system_prompt", "harness_id", "model_profile_id",
    "tool_ids_json", "policy_json",
)


def diff_versions(
    db, tenant_id: str, agent_id: str, version_a_id: str, version_b_id: str
) -> dict[str, Any] | None:
    """Diff two immutable snapshots field by field."""
    a = _version_row(db, tenant_id, agent_id, version_a_id)
    b = _version_row(db, tenant_id, agent_id, version_b_id)
    if not a or not b:
        return None
    changes: list[dict[str, Any]] = []
    for field in _DIFF_FIELDS:
        va = _loaded(a[field]) if a[field] is not None else None
        vb = _loaded(b[field]) if b[field] is not None else None
        if _canonical(va) != _canonical(vb):
            changes.append({"field": field, "from": va, "to": vb})
    return {
        "version_a": {"id": str(a["id"]), "version": int(a["version"])},
        "version_b": {"id": str(b["id"]), "version": int(b["version"])},
        "changed_fields": [c["field"] for c in changes],
        "changes": changes,
    }


def rollback_to_version(
    db, tenant_id: str, agent_id: str, version_id: str, created_by: str | None = None
) -> dict[str, Any] | None:
    """Restore ``agent_definitions`` + tool bindings to a historical snapshot.

    The restore rewrites the mutable definition to match the snapshot, then a
    new version is minted (config is now identical to the rollback target, so a
    later rollback again is a no-op). Returns the freshly-created version.
    """
    version = _version_row(db, tenant_id, agent_id, version_id)
    if not version:
        return None
    tool_ids = _loaded(version["tool_ids_json"]) or []
    policy = _loaded(version["policy_json"]) or {}
    policy_tools = {str(t.get("id")): t for t in (policy.get("tools") or [])}
    db.execute(
        "UPDATE agent_definitions SET name=?, description=?, system_prompt=?, harness_id=?, model_profile_id=? "
        "WHERE id=? AND tenant_id=?",
        (
            version["name"], version["description"], (version["system_prompt"] or ""),
            version["harness_id"], version["model_profile_id"], agent_id, tenant_id,
        ),
    )
    db.execute(
        "DELETE FROM agent_tool_bindings WHERE tenant_id=? AND agent_id=?", (tenant_id, agent_id)
    )
    for tool_id in tool_ids:
        requires_approval = bool(policy_tools.get(str(tool_id), {}).get("requires_approval", False))
        db.execute(
            "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) "
            "VALUES(?,?,?,?,?,?)",
            (str(uuid.uuid4()), tenant_id, agent_id, tool_id, True, requires_approval),
        )
    return ensure_agent_version(db, tenant_id, agent_id, created_by)

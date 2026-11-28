"""Synchronize discovered MCP tools without deleting bindings or audit history."""
from __future__ import annotations

import json
import uuid


def synchronize_server_tools(db, tenant_id: str, server, discovered: list[dict]) -> dict:
    names = [item["name"] for item in discovered]
    if len(names) != len(set(names)):
        raise ValueError("MCP server returned duplicate tool names")
    current = db.execute(
        "SELECT * FROM tool_definitions WHERE tenant_id=? AND server_id=? ORDER BY created_at,version",
        (tenant_id, server["id"]),
    ).fetchall()
    by_remote: dict[str, list] = {}
    for row in current:
        by_remote.setdefault(row["remote_name"], []).append(row)

    changed = 0
    created = 0
    for item in discovered:
        remote_name = item["name"]
        description = item.get("description", "")[:1000]
        schema = json.dumps(item["inputSchema"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        history = by_remote.get(remote_name, [])
        active = next((row for row in reversed(history) if row["enabled"]), None)
        if active and json.loads(active["input_schema_json"]) == json.loads(schema) and active["description"] == description:
            continue
        version_number = max((int(row["version"].split(".")[-1]) for row in history), default=-1) + 1
        version = f"1.0.{version_number}"
        tool_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,server_id,remote_name,risk_level) "
            "VALUES(?,?,?,?,?,?,'mcp',?,?,?)",
            (tool_id, tenant_id, f"{server['name']}__{remote_name}", version, description, schema,
             server["id"], remote_name, active["risk_level"] if active else "HIGH"),
        )
        if active:
            bindings = db.execute(
                "SELECT tenant_id,agent_id,enabled,requires_approval FROM agent_tool_bindings WHERE tool_id=?",
                (active["id"],),
            ).fetchall()
            for binding in bindings:
                db.execute(
                    "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(agent_id,tool_id) DO NOTHING",
                    (str(uuid.uuid4()), binding["tenant_id"], binding["agent_id"], tool_id,
                     binding["enabled"], binding["requires_approval"]),
                )
            db.execute("UPDATE tool_definitions SET enabled=FALSE WHERE id=?", (active["id"],))
            changed += 1
        else:
            created += 1

    removed = 0
    for remote_name, history in by_remote.items():
        if remote_name not in names:
            removed += db.execute(
                "UPDATE tool_definitions SET enabled=FALSE WHERE server_id=? AND remote_name=? AND enabled=TRUE",
                (server["id"], remote_name),
            ).rowcount
    return {"created": created, "versioned": changed, "disabled": removed}

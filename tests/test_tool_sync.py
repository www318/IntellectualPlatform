import json
import uuid

from services.api import database
from services.api.tool_sync import synchronize_server_tools


def test_mcp_sync_versions_schema_without_deleting_agent_bindings(tmp_path, monkeypatch):
    database.initialize()
    db = database.connect()
    tenant, user, agent, server_id, tool_id, binding = (str(uuid.uuid4()) for _ in range(6))
    try:
        db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Tenant', ?)", (tenant, tenant))
        db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'u@example.test','User','hash')", (user, tenant))
        db.execute("INSERT INTO agent_definitions(id,tenant_id,created_by,name) VALUES(?,?,?,'Agent')", (agent, tenant, user))
        db.execute("INSERT INTO mcp_servers(id,tenant_id,name,endpoint_url) VALUES(?,?,'erp','http://erp.local/mcp')", (server_id, tenant))
        db.execute(
            "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,server_id,remote_name) "
            "VALUES(?,?,'erp__update','1.0.0','Update',?,'mcp',?,'update')",
            (tool_id, tenant, json.dumps({"type": "object"}), server_id),
        )
        db.execute("INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,requires_approval) VALUES(?,?,?,?,TRUE)", (binding, tenant, agent, tool_id))
        db.commit()
        server = db.execute("SELECT * FROM mcp_servers WHERE id=?", (server_id,)).fetchone()
        updated = [{"name": "update", "description": "Update", "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}}}]
        assert synchronize_server_tools(db, tenant, server, updated) == {"created": 0, "versioned": 1, "disabled": 0}
        rows = db.execute("SELECT id,version,enabled FROM tool_definitions WHERE server_id=? ORDER BY version", (server_id,)).fetchall()
        assert [(row["version"], row["enabled"]) for row in rows] == [("1.0.0", 0), ("1.0.1", 1)]
        assert db.execute("SELECT requires_approval FROM agent_tool_bindings WHERE tool_id=?", (rows[1]["id"],)).fetchone()[0] == 1
        assert synchronize_server_tools(db, tenant, server, updated) == {"created": 0, "versioned": 0, "disabled": 0}
        assert synchronize_server_tools(db, tenant, server, []) == {"created": 0, "versioned": 0, "disabled": 1}
        assert db.execute("SELECT COUNT(*) FROM tool_definitions WHERE server_id=?", (server_id,)).fetchone()[0] == 2
    finally:
        db.close()

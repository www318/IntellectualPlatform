import json

from services.api import database
from services.api.tool_sync import synchronize_server_tools


def test_mcp_sync_versions_schema_without_deleting_agent_bindings(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "tools.db"))
    database.initialize()
    db = database.connect()
    try:
        db.execute("INSERT INTO tenants(id,name,slug) VALUES('t','Tenant','tenant')")
        db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES('u','t','u@example.test','User','hash')")
        db.execute("INSERT INTO agent_definitions(id,tenant_id,created_by,name) VALUES('a','t','u','Agent')")
        db.execute("INSERT INTO mcp_servers(id,tenant_id,name,endpoint_url) VALUES('s','t','erp','http://erp.local/mcp')")
        db.execute("INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,server_id,remote_name) VALUES('old','t','erp__update','1.0.0','Update',?,'mcp','s','update')", (json.dumps({"type": "object"}),))
        db.execute("INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,requires_approval) VALUES('binding','t','a','old',1)")
        db.commit()
        server = db.execute("SELECT * FROM mcp_servers WHERE id='s'").fetchone()
        updated = [{"name": "update", "description": "Update", "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}}}]
        assert synchronize_server_tools(db, "t", server, updated) == {"created": 0, "versioned": 1, "disabled": 0}
        rows = db.execute("SELECT id,version,enabled FROM tool_definitions WHERE server_id='s' ORDER BY version").fetchall()
        assert [(row["version"], row["enabled"]) for row in rows] == [("1.0.0", 0), ("1.0.1", 1)]
        assert db.execute("SELECT requires_approval FROM agent_tool_bindings WHERE tool_id=?", (rows[1]["id"],)).fetchone()[0] == 1
        assert synchronize_server_tools(db, "t", server, updated) == {"created": 0, "versioned": 0, "disabled": 0}
        assert synchronize_server_tools(db, "t", server, []) == {"created": 0, "versioned": 0, "disabled": 1}
        assert db.execute("SELECT COUNT(*) FROM tool_definitions WHERE server_id='s'").fetchone()[0] == 2
    finally:
        db.close()

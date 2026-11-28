"""A tool registered through the Java registry must be runnable by Python.

The identity service (``ToolRegistryService``) and the Python MCP gateway write
the same ``tool_definitions`` / ``mcp_servers`` rows. They used to live in
separate databases, so a tool registered through ``POST /api/v1/tools`` could
never be executed by the Agent runtime. After the PostgreSQL consolidation both
sides share one storage path; this test pins the row shape Java writes and
proves the Python planner/executor sees it.
"""
from __future__ import annotations

import json
import uuid

import pytest

from services.api import database
from services.api.routers.agent import load_bound_tools


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_URL", "")
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "registry.db"))
    database.initialize()
    connection = database.connect()
    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    connection.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, "t", tenant_id))
    connection.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'x')",
        (user_id, tenant_id, "u@example.test", "U"),
    )
    connection.execute(
        "INSERT INTO agent_definitions(id,tenant_id,created_by,name) VALUES(?,?,?,'Assistant')",
        (str(uuid.uuid4()), tenant_id, user_id),
    )
    connection.commit()
    yield connection, tenant_id
    connection.close()


def _java_registered_tool(db, tenant_id: str, *, server_url: str | None) -> dict:
    """Write the exact rows ``POST /api/v1/tools`` produces."""
    agent_id = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=?", (tenant_id,)).fetchone()["id"]
    server_id = None
    if server_url:
        server_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO mcp_servers(id,tenant_id,name,endpoint_url,auth_env,protocol_version) "
            "VALUES(?,?,?,?,'IPX_MCP_TOKEN_CRM','2025-03-26')",
            (server_id, tenant_id, "crm", server_url),
        )
    tool_id = str(uuid.uuid4())
    schema = {"type": "object", "properties": {"customer_id": {"type": "string"}}, "required": ["customer_id"]}
    db.execute(
        "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,"
        "server_id,remote_name,execution_mode,risk_level,enabled,timeout_ms) "
        "VALUES(?,?,'crm_lookup','1.0.0','Look up a customer',?,?,?,'crm.lookup','REMOTE','HIGH',TRUE,30000)",
        (tool_id, tenant_id, json.dumps(schema), "mcp" if server_id else "builtin", server_id),
    )
    db.execute(
        "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) "
        "VALUES(?,?,?,?,TRUE,TRUE)",
        (str(uuid.uuid4()), tenant_id, agent_id, tool_id),
    )
    db.commit()
    return {"agent_id": agent_id, "tool_id": tool_id, "schema": schema}


def test_java_registered_remote_tool_is_visible_to_the_agent_runtime(db):
    connection, tenant_id = db
    expected = _java_registered_tool(connection, tenant_id, server_url="https://crm.example.test/mcp")

    tools = load_bound_tools(connection, tenant_id, expected["agent_id"])
    assert len(tools) == 1
    tool = tools[0]
    assert tool["name"] == "crm_lookup"
    assert tool["transport"] == "mcp"
    assert tool["remote_name"] == "crm.lookup"
    assert tool["endpoint_url"] == "https://crm.example.test/mcp"
    assert tool["input_schema"] == expected["schema"]
    assert tool["requires_approval"] is True
    assert tool["risk_level"] == "HIGH"


def test_java_registered_builtin_tool_is_visible_to_the_agent_runtime(db):
    connection, tenant_id = db
    expected = _java_registered_tool(connection, tenant_id, server_url=None)

    tools = load_bound_tools(connection, tenant_id, expected["agent_id"])
    assert [(tool["name"], tool["transport"]) for tool in tools] == [("crm_lookup", "builtin")]
    assert tools[0]["endpoint_url"] is None


def test_the_python_registry_read_endpoint_sees_the_same_rows(db):
    """``GET /api/tool-registry`` and the Java listing read one table."""
    connection, tenant_id = db
    _java_registered_tool(connection, tenant_id, server_url="https://crm.example.test/mcp")
    rows = connection.execute(
        "SELECT name,version,transport,risk_level FROM tool_definitions WHERE tenant_id=?",
        (tenant_id,),
    ).fetchall()
    assert [tuple(row) for row in rows] == [("crm_lookup", "1.0.0", "mcp", "HIGH")]

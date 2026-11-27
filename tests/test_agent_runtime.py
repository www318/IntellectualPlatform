from __future__ import annotations

from services.agent_runtime.core import RunState, ToolRegistry


def test_registry_validates_arguments_and_blocks_unlisted_tools():
    registry = ToolRegistry()
    registry.register("lookup", "Read a value", lambda key: {"key": key}, {
        "type": "object", "properties": {"key": {"type": "string"}},
        "required": ["key"], "additionalProperties": False,
    })
    assert registry.invoke("lookup", {"key": "value"}) == {"key": "value"}
    try:
        registry.invoke("lookup", {"other": "value"})
    except ValueError as error:
        assert "Missing required" in str(error)
    else:
        raise AssertionError("Required tool arguments must be enforced")
    try:
        registry.invoke("shell", {})
    except KeyError as error:
        assert "not permitted" in str(error)
    else:
        raise AssertionError("Tools outside the allow-list must be rejected")


def test_registry_requires_approval_for_side_effect_tools():
    registry = ToolRegistry()
    registry.register("write", "A side-effecting tool", lambda: "done", requires_approval=True)
    try:
        registry.invoke("write", {})
    except PermissionError as error:
        assert "approval" in str(error)
    else:
        raise AssertionError("Side effects must be gated by explicit approval")
    assert registry.invoke("write", {}, approved=True) == "done"
    assert registry.describe()[0]["annotations"]["readOnlyHint"] is False


def test_agent_runs_are_persisted_with_steps_and_conversation_memory(tmp_path, monkeypatch):
    from services.api import database
    from services.api.main import QueryRequest, execute_agent_run

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "agent.db"))
    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES('t1','Tenant','tenant')")
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES('u1','t1','user@example.test','User','hash')")
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name) VALUES('kb1','t1','Knowledge')")
    db.execute("INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status) VALUES('d1','t1','kb1','guide.txt','text/plain','Deploy with a signed release and verify the health endpoint.',60,'indexed')")
    auth = {"tenant": "t1", "sub": "u1"}

    first = execute_agent_run("kb1", QueryRequest(question="How do we deploy?"), auth, db)
    second = execute_agent_run("kb1", QueryRequest(question="What should we verify?", conversation_id=first["conversation_id"]), auth, db)

    assert first["status"] == RunState.COMPLETED
    assert first["run_id"] != second["run_id"]
    assert first["conversation_id"] == second["conversation_id"]
    assert len(db.execute("SELECT id FROM agent_run_steps WHERE run_id=? AND status='completed'", (first["run_id"],)).fetchall()) == 1
    messages = db.execute("SELECT role FROM agent_messages WHERE conversation_id=? ORDER BY sequence_no", (first["conversation_id"],)).fetchall()
    assert [message["role"] for message in messages] == ["user", "assistant", "user", "assistant"]
    db.close()


def test_mcp_streamable_http_json_tools_and_origin_guard(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from services.api import database
    from services.api.main import app

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "mcp.db"))
    headers = {"Accept": "application/json, text/event-stream", "Origin": "http://localhost:8000"}
    with TestClient(app) as client:
        registered = client.post("/api/auth/register", json={
            "tenant_name": "MCP Test", "name": "MCP User", "email": "mcp@example.test", "password": "strong-password-123",
        })
        assert registered.status_code == 201
        bearer = {**headers, "Authorization": f"Bearer {registered.json()['access_token']}"}
        created = client.post("/api/knowledge-bases", headers=bearer, json={"name": "Manuals", "description": ""})
        kb_id = created.json()["id"]
        init = client.post("/api/mcp", headers=bearer, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
        assert init.status_code == 200
        assert init.json()["result"]["serverInfo"]["name"] == "ipx-agent-runtime"
        listed = client.post("/api/mcp", headers=bearer, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert listed.json()["result"]["tools"][0]["name"] == "knowledge_search"
        found = client.post("/api/mcp", headers=bearer, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "knowledge_search", "arguments": {"knowledge_base_id": kb_id, "query": "Find deployment instructions"}}})
        assert found.json()["result"]["isError"] is False
        denied = client.post("/api/mcp", headers={**bearer, "Origin": "https://untrusted.example"}, json={"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
        assert denied.status_code == 403

        started = client.post(f"/api/knowledge-bases/{kb_id}/agent", headers=bearer, json={"question": "How is deployment done?"})
        assert started.status_code == 200
        conversation = client.get(f"/api/agent/conversations/{started.json()['conversation_id']}", headers=bearer)
        assert [message["role"] for message in conversation.json()["messages"]] == ["user", "assistant"]

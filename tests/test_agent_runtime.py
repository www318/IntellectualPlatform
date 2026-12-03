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


def test_internal_mcp_hmac_signs_identity_and_exact_body():
    from services.mcp_server.auth import McpContext, canonical_signature, verify_signature

    context = McpContext("tenant-a", "user-a", "agent-a", "", "1800000000", "nonce-1")
    signature = canonical_signature("secret", context, "POST", "/mcp", b'{"jsonrpc":"2.0"}')
    assert verify_signature("secret", context, "POST", "/mcp", b'{"jsonrpc":"2.0"}', signature)
    assert not verify_signature("secret", context, "POST", "/mcp", b'{"jsonrpc":"2.0","id":1}', signature)
    assert not verify_signature("wrong", context, "POST", "/mcp", b'{"jsonrpc":"2.0"}', signature)


def test_internal_mcp_signature_binds_tenant_user_agent_and_approval():
    """A holder of the shared secret must not be able to re-point a request at another identity."""
    from services.mcp_server.auth import McpContext, canonical_signature, verify_signature

    body = b'{"jsonrpc":"2.0","id":"1","method":"tools/call"}'
    base = McpContext("tenant-a", "user-a", "agent-a", "approval-a", "1800000000", "nonce-1")
    signature = canonical_signature("secret", base, "POST", "/mcp", body)

    # Every identity field is covered by the signature, so swapping one breaks it.
    for field, swapped in (
        ("tenant_id", "tenant-b"),
        ("user_id", "user-b"),
        ("agent_id", "agent-b"),
        ("approval_id", "approval-b"),
    ):
        tampered = McpContext(
            tenant_id=base.tenant_id, user_id=base.user_id, agent_id=base.agent_id,
            approval_id=base.approval_id, timestamp=base.timestamp, nonce=base.nonce,
        )
        object.__setattr__(tampered, field, swapped)
        assert not verify_signature("secret", tampered, "POST", "/mcp", body, signature), field
        assert canonical_signature("secret", base, "POST", "/mcp", body) != canonical_signature(
            "secret", tampered, "POST", "/mcp", body
        ), field


def test_official_mcp_sdk_handshake_tool_discovery_and_tenant_bound_search(tmp_path, monkeypatch):
    import json
    import time
    import uuid

    from fastapi.testclient import TestClient
    from services.api import database
    from conftest import issue_token
    from services.mcp_server.main import app as mcp_app

    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "sdk-test-secret")
    monkeypatch.setenv("IPX_MCP_ALLOWED_HOSTS", "localhost:8104")
    monkeypatch.setenv("IPX_MCP_ALLOWED_ORIGINS", "https://trusted.example")
    database.initialize()
    db = database.connect()
    tenant_sdk, tenant_other = str(uuid.uuid4()), str(uuid.uuid4())
    user_sdk, user_other = str(uuid.uuid4()), str(uuid.uuid4())
    kb_sdk, kb_other, doc_sdk = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'SDK Tenant', ?)", (tenant_sdk, tenant_sdk))
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Other Tenant', ?)", (tenant_other, tenant_other))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'sdk@example.test','SDK User','hash')", (user_sdk, tenant_sdk))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'other@example.test','Other User','hash')", (user_other, tenant_other))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'SDK Knowledge',?)", (kb_sdk, tenant_sdk, user_sdk))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Other Knowledge',?)", (kb_other, tenant_other, user_other))
    db.execute("INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status,created_by) VALUES(?,?,?,'policy.txt','text/plain','Annual leave policy allows twenty days per year.',49,'indexed',?)", (doc_sdk, tenant_sdk, kb_sdk, user_sdk))
    agent_id = database.seed_agent_platform(db, tenant_sdk, user_sdk)
    other_agent_id = database.seed_agent_platform(db, tenant_other, user_other)
    db.commit()
    db.close()

    def signed_headers(
        body: bytes,
        method: str = "POST",
        path: str = "/mcp",
        session_id: str | None = None,
        protocol: str | None = None,
        origin: str | None = None,
        tenant_id: str = tenant_sdk,
        user_id: str = user_sdk,
        agent: str | None = None,
    ):
        from services.mcp_server.auth import McpContext, sign_headers

        timestamp, nonce = str(int(time.time())), str(uuid.uuid4())
        context = McpContext(tenant_id, user_id, agent if agent is not None else agent_id, "", timestamp, nonce)
        headers = {
            "Host": "localhost:8104", "Accept": "application/json, text/event-stream", "Content-Type": "application/json",
            **sign_headers("sdk-test-secret", context, method, path, body),
        }
        if session_id:
            headers["MCP-Session-Id"] = session_id
        if protocol:
            headers["MCP-Protocol-Version"] = protocol
        if origin:
            headers["Origin"] = origin
        return headers

    def read_jsonrpc(response):
        if "application/json" in response.headers.get("content-type", ""):
            return response.json()
        events = [line[6:].strip() for line in response.text.splitlines() if line.startswith("data:") and line[6:].strip()]
        assert events, response.text
        return json.loads(events[-1])

    with TestClient(mcp_app) as client:
        init_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "pytest", "version": "1"}}}, separators=(",", ":")).encode()
        blocked = client.post("/mcp", content=init_body, headers=signed_headers(init_body, origin="https://untrusted.example"))
        assert blocked.status_code == 403
        initialized = client.post("/mcp", content=init_body, headers=signed_headers(init_body))
        assert initialized.status_code == 200
        init_result = read_jsonrpc(initialized)["result"]
        session_id = initialized.headers.get("MCP-Session-Id")
        protocol = init_result["protocolVersion"]

        notice = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}, separators=(",", ":")).encode()
        ack = client.post("/mcp", content=notice, headers=signed_headers(notice, session_id=session_id, protocol=protocol))
        assert ack.status_code == 202

        list_body = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_agent_tools", "arguments": {"agent_id": agent_id}}}, separators=(",", ":")).encode()
        listed = client.post("/mcp", content=list_body, headers=signed_headers(list_body, session_id=session_id, protocol=protocol))
        # One content item per bound tool; the order follows the tool name.
        listed_text = "".join(item["text"] for item in read_jsonrpc(listed)["result"]["content"])
        assert "knowledge_search" in listed_text

        call_body = json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "knowledge_search", "arguments": {"agent_id": agent_id, "knowledge_base_id": kb_sdk, "query": "How many annual leave days?", "limit": 3}}}, separators=(",", ":")).encode()
        called = client.post("/mcp", content=call_body, headers=signed_headers(call_body, session_id=session_id, protocol=protocol))
        assert called.status_code == 200
        assert "twenty days" in read_jsonrpc(called)["result"]["content"][0]["text"]
        db = database.connect()
        db.execute("UPDATE tool_definitions SET risk_level='HIGH' WHERE tenant_id=? AND name='knowledge_search'", (tenant_sdk,))
        db.commit()
        db.close()
        denied = client.post("/mcp", content=call_body, headers=signed_headers(call_body, session_id=session_id, protocol=protocol))
        assert read_jsonrpc(denied)["result"]["isError"] is True

        # --- tenant swap after signing must be rejected outright ---
        swap_body = json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_agent_tools", "arguments": {"agent_id": other_agent_id}}}, separators=(",", ":")).encode()
        honest = signed_headers(swap_body, tenant_id=tenant_sdk, user_id=user_sdk, agent=agent_id)
        # Same signature bytes, tenant header rewritten to another tenant.
        swapped = dict(honest)
        swapped["x-ipx-tenant-id"] = tenant_other
        assert swapped["x-ipx-signature"] == honest["x-ipx-signature"]
        rejected = client.post("/mcp", content=swap_body, headers=swapped)
        assert rejected.status_code == 401
        assert "signature" in rejected.text.lower()

        # A request that omits the signature version is rejected too.
        legacy = signed_headers(swap_body, tenant_id=tenant_sdk, user_id=user_sdk, agent=agent_id)
        legacy.pop("x-ipx-signature-version")
        assert client.post("/mcp", content=swap_body, headers=legacy).status_code == 401

        # A correctly signed request for the other tenant is accepted, proving
        # the rejection above comes from the binding and not from a broken path.
        other_body = json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "list_agent_tools", "arguments": {"agent_id": other_agent_id}}}, separators=(",", ":")).encode()
        allowed = client.post(
            "/mcp",
            content=other_body,
            headers=signed_headers(other_body, tenant_id=tenant_other, user_id=user_other, agent=other_agent_id),
        )
        assert allowed.status_code == 200
        allowed_text = "".join(item["text"] for item in read_jsonrpc(allowed)["result"]["content"])
        assert "knowledge_search" in allowed_text


def test_agent_runs_are_persisted_with_steps_and_conversation_memory(tmp_path, monkeypatch):
    import asyncio
    import uuid

    from services.api import database
    from services.api.main import QueryRequest, execute_agent_run

    database.initialize()
    db = database.connect()
    tenant, user, kb, doc = (str(uuid.uuid4()) for _ in range(4))
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Tenant', ?)", (tenant, tenant))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'user@example.test','User','hash')", (user, tenant))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Knowledge',?)", (kb, tenant, user))
    database.seed_agent_platform(db, tenant, user)
    db.execute("INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status,created_by) VALUES(?,?,?,'guide.txt','text/plain','Deploy with a signed release and verify the health endpoint.',60,'indexed',?)", (doc, tenant, kb, user))
    auth = {"tenant": tenant, "sub": user}

    first = asyncio.run(execute_agent_run(kb, QueryRequest(question="How do we deploy?"), auth, db))
    second = asyncio.run(execute_agent_run(kb, QueryRequest(question="What should we verify?", conversation_id=first["conversation_id"]), auth, db))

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
    from conftest import register_account

    headers = {"Accept": "application/json, text/event-stream", "Origin": "http://localhost:8000"}
    with TestClient(app) as client:
        account = register_account(tenant_name="MCP Test", name="MCP User", email="mcp@example.test")
        bearer = {**headers, "Authorization": f"Bearer {account['access_token']}"}
        created = client.post("/api/knowledge-bases", headers=bearer, json={"name": "Manuals", "description": ""})
        kb_id = created.json()["id"]
        init = client.post("/api/mcp", headers=bearer, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
        assert init.status_code == 200
        assert init.json()["result"]["serverInfo"]["name"] == "ipx-agent-runtime"
        listed = client.post("/api/mcp", headers=bearer, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        # tools/list order is not part of the protocol; look the tool up by name.
        assert "knowledge_search" in [tool["name"] for tool in listed.json()["result"]["tools"]]
        found = client.post("/api/mcp", headers=bearer, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "knowledge_search", "arguments": {"knowledge_base_id": kb_id, "query": "Find deployment instructions"}}})
        assert found.json()["result"]["isError"] is False
        denied = client.post("/api/mcp", headers={**bearer, "Origin": "https://untrusted.example"}, json={"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
        assert denied.status_code == 403

        started = client.post(f"/api/knowledge-bases/{kb_id}/agent", headers=bearer, json={"question": "How is deployment done?"})
        assert started.status_code == 200
        conversation = client.get(f"/api/agent/conversations/{started.json()['conversation_id']}", headers=bearer)
        assert [message["role"] for message in conversation.json()["messages"]] == ["user", "assistant"]


def test_agent_tool_binding_and_two_person_approval_audit(tmp_path, monkeypatch):
    import json
    import uuid

    from fastapi.testclient import TestClient
    from services.api import database
    from services.api.main import app
    from conftest import issue_token, register_account

    headers = {"Accept": "application/json, text/event-stream", "Origin": "http://localhost:8000"}
    with TestClient(app) as client:
        account = register_account(tenant_name="Tool Platform", name="Requester", email="requester@example.test")
        tenant_id = account["user"]["tenant_id"]
        requester_id = account["user"]["id"]
        requester_headers = {**headers, "Authorization": f"Bearer {account['access_token']}"}
        default_agent = client.get("/api/agents", headers=requester_headers).json()[0]
        db = database.connect()
        remote_tool_id, server_id = str(uuid.uuid4()), str(uuid.uuid4())
        db.execute("INSERT INTO mcp_servers(id,tenant_id,name,endpoint_url) VALUES(?,?,'calendar','https://calendar.example/mcp')", (server_id, tenant_id))
        schema = {"type": "object", "properties": {"event_id": {"type": "string"}}, "required": ["event_id"], "additionalProperties": False}
        db.execute("INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,server_id,remote_name) VALUES(?,?,'calendar__delete_event','1.0.0','Delete a calendar event',?,'mcp',?,'delete_event')", (remote_tool_id, tenant_id, json.dumps(schema), server_id))
        db.execute("INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,requires_approval) VALUES(?,?,?,?,FALSE)", (str(uuid.uuid4()), tenant_id, default_agent["id"], remote_tool_id))
        approver_id = str(uuid.uuid4())
        approver_role = str(uuid.uuid4())
        db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,'Approver','hash')", (approver_id, tenant_id, "approver@example.test"))
        admin_role = db.execute("SELECT id FROM roles WHERE tenant_id=? AND name='admin'", (tenant_id,)).fetchone()["id"]
        db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, approver_id, admin_role))
        db.commit()
        db.close()

        pending = client.post("/api/mcp", headers=requester_headers, json={"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"agent_id": default_agent["id"], "name": "calendar__delete_event", "arguments": {"event_id": "ev-1"}, "approver_user_id": approver_id}})
        result = pending.json()["result"]["structuredContent"]
        assert result["approval_required"] is True
        approval_id = result["approval_id"]
        db = database.connect()
        db.execute("UPDATE tool_executions SET arguments_json=? WHERE id=(SELECT execution_id FROM tool_approvals WHERE id=?)", (json.dumps({"event_id": "ev-2"}), approval_id))
        db.commit()
        db.close()
        approver_headers = {**headers, "Authorization": f"Bearer {issue_token(approver_id, tenant_id)}"}
        tampered = client.post(f"/api/tool-approvals/{approval_id}/decision", headers=approver_headers, json={"decision": "approved"})
        assert tampered.status_code == 409
        db = database.connect()
        db.execute("UPDATE tool_executions SET arguments_json=? WHERE id=(SELECT execution_id FROM tool_approvals WHERE id=?)", (json.dumps({"event_id": "ev-1"}), approval_id))
        db.commit()
        db.close()
        resolved = client.post(f"/api/tool-approvals/{approval_id}/decision", headers=approver_headers, json={"decision": "rejected", "reason": "Requester lacks authority"})
        assert resolved.json()["status"] == "rejected"
        repeated = client.post(f"/api/tool-approvals/{approval_id}/decision", headers=approver_headers, json={"decision": "rejected"})
        assert repeated.status_code == 409
        assert client.get("/api/tool-approvals", headers=approver_headers).json()[0]["status"] == "rejected"


def test_strip_citation_markers_removes_inline_ids():
    from services.agent_runtime.execution import strip_citation_markers

    assert strip_citation_markers("回答如下 [web-001]。") == "回答如下。"
    assert strip_citation_markers("A【doc-12】B") == "AB"
    # 普通方括号与 Markdown 链接不能被吞掉。
    assert strip_citation_markers("保留 [1] 与 [x](y)") == "保留 [1] 与 [x](y)"

"""Dynamic tool selection and the remote tool execution path."""
from __future__ import annotations

import json
import uuid

from services.agent_runtime.tool_selector import (
    build_arguments,
    build_function_schema,
    can_derive_arguments,
    score_tool,
    select_tool,
    tokenize,
)

CRM_TOOL = {
    "id": "tool-crm",
    "name": "crm_customer_lookup",
    "description": "查询企业 CRM 客户信息",
    "input_schema": {
        "type": "object",
        "properties": {"customer_id": {"type": "string"}},
        "required": ["customer_id"],
        "additionalProperties": False,
    },
    "enabled": True,
}
SEARCH_TOOL = {
    "id": "tool-search",
    "name": "knowledge_search",
    "description": "Search authorized documents in the selected knowledge base",
    "input_schema": {
        "type": "object",
        "properties": {"question": {"type": "string"}},
        "required": ["question"],
        "additionalProperties": False,
    },
    "enabled": True,
}


def test_tokenizer_splits_latin_words_and_cjk_characters():
    assert tokenize("C-10086") == ["c", "10086"]
    assert tokenize("查询客户") == ["查", "询", "客", "户"]
    assert tokenize("") == []


def test_function_schema_follows_the_openai_function_calling_shape():
    schema = build_function_schema([CRM_TOOL, SEARCH_TOOL])
    assert [entry["function"]["name"] for entry in schema] == ["crm_customer_lookup", "knowledge_search"]
    assert schema[0]["type"] == "function"
    assert schema[0]["function"]["parameters"]["required"] == ["customer_id"]


def test_deterministic_selection_prefers_the_lexically_matching_tool():
    choice = select_tool("查询客户 C-10086 的资料", [SEARCH_TOOL, CRM_TOOL])
    assert choice["tool"]["name"] == "crm_customer_lookup"
    assert choice["mode"] == "deterministic"
    assert score_tool("查询客户 C-10086 的资料", CRM_TOOL) > score_tool("查询客户 C-10086 的资料", SEARCH_TOOL)


def test_selection_falls_back_to_the_first_enabled_tool():
    choice = select_tool("what is the deploy process", [SEARCH_TOOL])
    assert choice["tool"]["name"] == "knowledge_search"
    assert choice["mode"] == "fallback"


def test_disabled_tools_are_never_selected():
    disabled = dict(CRM_TOOL, enabled=False)
    choice = select_tool("查询客户资料", [disabled, SEARCH_TOOL])
    assert choice["tool"]["name"] == "knowledge_search"


def test_fallback_prefers_a_tool_whose_arguments_can_be_derived():
    """A tool whose required argument is missing from the question would fail
    the platform side schema validation, so it must not win the fallback."""
    choice = select_tool("How do we deploy?", [CRM_TOOL, SEARCH_TOOL])
    assert choice["tool"]["name"] == "knowledge_search"
    assert choice["mode"] == "fallback"


def test_lexical_match_without_a_usable_argument_falls_back_to_a_derivable_tool():
    choice = select_tool("查询客户资料", [CRM_TOOL, SEARCH_TOOL])
    assert choice["tool"]["name"] == "knowledge_search"


def test_can_derive_arguments_reports_whether_the_question_is_sufficient():
    assert can_derive_arguments(SEARCH_TOOL, "How do we deploy?") is True
    assert can_derive_arguments(CRM_TOOL, "查询客户 C-10086 的资料") is True
    assert can_derive_arguments(CRM_TOOL, "查询客户资料") is False


def test_planner_choice_wins_and_supplies_the_arguments():
    def planner(question, schema):
        names = [entry["function"]["name"] for entry in schema]
        assert "crm_customer_lookup" in names
        return {"name": "crm_customer_lookup", "arguments": {"customer_id": "C-10086"}}

    choice = select_tool("anything", [SEARCH_TOOL, CRM_TOOL], planner=planner)
    assert choice["tool"]["name"] == "crm_customer_lookup"
    assert choice["arguments"] == {"customer_id": "C-10086"}
    assert choice["mode"] == "planner"


def test_a_failing_planner_falls_back_to_the_deterministic_path():
    def planner(question, schema):
        raise RuntimeError("model unavailable")

    choice = select_tool("查询客户 C-10086 的资料", [CRM_TOOL, SEARCH_TOOL], planner=planner)
    assert choice["tool"]["name"] == "crm_customer_lookup"
    assert choice["mode"] == "deterministic"


def test_arguments_only_use_declared_string_properties():
    arguments = build_arguments(SEARCH_TOOL, "How do we deploy?")
    assert arguments == {"question": "How do we deploy?"}
    assert build_arguments(CRM_TOOL, "查询客户") == {}


def test_agent_run_dispatches_a_bound_remote_tool_through_the_gateway(tmp_path, monkeypatch):
    """A registered enterprise tool is discovered, selected and executed."""
    import os
    import socket
    import subprocess
    import sys
    import time
    from pathlib import Path

    import httpx
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app as api_app
    from conftest import register_account

    root = Path(__file__).resolve().parents[1]
    example = root / "examples" / "mcp" / "python"
    secret = "selector-test-secret"

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    env = dict(os.environ)
    env["IPX_INTERNAL_HMAC_SECRET"] = secret
    env["IPX_MCP_PORT"] = str(port)
    server = subprocess.Popen([sys.executable, "server.py"], cwd=example, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        deadline = time.time() + 30
        ready = False
        while time.time() < deadline and not ready:
            try:
                ready = httpx.get(f"http://127.0.0.1:{port}/health", timeout=2.0, trust_env=False).status_code == 200
            except httpx.HTTPError:
                time.sleep(0.2)
        assert ready, "reference MCP server did not start"

        monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", secret)
        monkeypatch.setenv("IPX_TOOLS_ALLOWED_HOSTS", "127.0.0.1")
        database.initialize()
        # register_account creates the tenant's administrator the way the
        # identity service does; endpoint management requires that role.
        account = register_account(tenant_name="Sel", name="Sel", email="sel@example.test")
        tenant, user = account["user"]["tenant_id"], account["user"]["id"]
        kb = str(uuid.uuid4())
        db = database.connect()
        db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Sel KB',?)", (kb, tenant, user))
        agent_id = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'", (tenant,)
        ).fetchone()["id"]
        db.commit()
        db.close()

        token = account["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        with TestClient(api_app) as client:
            registered = client.post(
                "/api/mcp/endpoints",
                headers=headers,
                json={"name": "crm-mcp", "endpointUrl": f"http://127.0.0.1:{port}/mcp"},
            )
            assert registered.status_code == 201, registered.text
            endpoint_id = registered.json()["id"]

            synced = client.post(f"/api/mcp/endpoints/{endpoint_id}/sync", headers=headers)
            assert synced.status_code == 200, synced.text
            assert "crm_customer_lookup" in synced.json()["tools"]

            registered_tools = client.get("/api/tools", headers=headers).json()
            crm = next(tool for tool in registered_tools if tool["remote_name"] == "crm_customer_lookup")
            assert crm["version"] == "1.0.0"

            # Discovery defaults remote tools to HIGH; this lookup is read-only.
            db = database.connect()
            db.execute("UPDATE tool_definitions SET risk_level='LOW' WHERE id=?", (crm["tool_id"],))
            db.commit()
            db.close()

            bound = client.put(f"/api/agents/{agent_id}/tools/{crm['tool_id']}", headers=headers, json={})
            assert bound.status_code == 200, bound.text
            assert bound.json()["enabled"] is True

            # The question mentions the customer, so the selector must pick the
            # CRM tool rather than knowledge_search.
            run = client.post(
                "/api/agent/runs",
                headers=headers,
                json={"knowledge_base_id": kb, "question": "查询客户 C-10086 的资料", "agent_id": agent_id},
            )
            assert run.status_code == 201, run.text
            payload = run.json()
            # The tenant facing tool name is prefixed with its endpoint.
            assert payload["plan"]["steps"][0]["tool"] == "crm-mcp__crm_customer_lookup"
            assert "张三" in payload["answer"]

            executions = client.get("/api/tool-executions", headers=headers).json()
            remote = [item for item in executions if item["tool_name"].endswith("crm_customer_lookup")]
            assert remote and remote[0]["status"] == "completed"
            assert remote[0]["tool_version"] == "1.0.0"

            # An Agent bound ONLY to the enterprise tool must still run:
            # knowledge_search must not be a hard requirement.
            db = database.connect()
            db.execute(
                "UPDATE agent_tool_bindings SET enabled=FALSE WHERE agent_id=? AND tenant_id=? AND tool_id IN "
                "(SELECT id FROM tool_definitions WHERE name='knowledge_search')",
                (agent_id, tenant),
            )
            db.commit()
            db.close()
            crm_only = client.post(
                "/api/agent/runs",
                headers=headers,
                json={"knowledge_base_id": kb, "question": "查询客户 C-10087 的资料", "agent_id": agent_id},
            )
            assert crm_only.status_code == 201, crm_only.text
            assert crm_only.json()["plan"]["steps"][0]["tool"] == "crm-mcp__crm_customer_lookup"
            assert "李四" in crm_only.json()["answer"]
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()

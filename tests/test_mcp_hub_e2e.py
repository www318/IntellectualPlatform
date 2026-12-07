"""External MCP hub end to end: manifest -> discover -> bind -> call -> audit.

The test starts a real HTTP MCP server (``examples/mcp/python/server.py`` in
bearer mode), so nothing is stubbed: the platform registers it from a manifest,
discovers its tools, dispatches a read call, parks a write call for approval,
runs the approved call through the same gateway, then proves the circuit breaker
and tenant isolation still hold.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_SERVER = ROOT / "examples" / "mcp" / "python" / "server.py"
TOKEN = "e2e-bearer-token"
HMAC_SECRET = "e2e-internal-hmac-secret"
TOKEN_ENV = "IPX_TOOL_SECRET_E2E"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_health(port: int, process: subprocess.Popen, timeout: float = 30.0) -> bool:
    import httpx

    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            return False
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=2.0, trust_env=False).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    return False


@pytest.fixture()
def mcp_server(monkeypatch):
    port = _free_port()
    env = dict(os.environ)
    env.update({
        "IPX_MCP_AUTH_MODE": "bearer",
        "IPX_MCP_EXAMPLE_TOKEN": TOKEN,
        "IPX_MCP_PORT": str(port),
        "IPX_MCP_HOST": "127.0.0.1",
    })
    process = subprocess.Popen([sys.executable, "server.py"], cwd=EXAMPLE_SERVER.parent, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert _wait_for_health(port, process), "reference MCP server did not start"
    monkeypatch.setenv("IPX_TOOLS_ALLOWED_HOSTS", "127.0.0.1")
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", HMAC_SECRET)
    monkeypatch.delenv("IPX_TEMPORAL_ADDRESS", raising=False)
    yield {"port": port, "process": process, "endpoint": f"http://127.0.0.1:{port}/mcp"}
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()


def _manifest(endpoint: str) -> dict:
    return {
        "apiVersion": "ipx.io/v1",
        "kind": "MCPServer",
        "metadata": {"name": "crm", "publisher": "ipx"},
        "spec": {
            "endpoint": endpoint,
            "transport": {"type": "streamable_http"},
            "credentials": [{"name": "token", "secretRef": TOKEN_ENV}],
            "policy": {"tenantIsolation": True, "readOnly": True, "timeoutSeconds": 30},
            "tools": {
                "defaultPolicy": "deny",
                "allow": ["crm_customer_lookup", "crm_customer_report"],
                "approvalRequired": ["crm_customer_report"],
            },
            "observability": {"tracing": True, "audit": True},
        },
    }


def _second_admin(db, tenant_id: str) -> tuple[str, str]:
    from conftest import issue_token

    approver_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,'Approver','hash')",
        (approver_id, tenant_id, f"approver-{approver_id[:8]}@example.test"),
    )
    role = db.execute("SELECT id FROM roles WHERE tenant_id=? AND name='admin'", (tenant_id,)).fetchone()["id"]
    db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, approver_id, role))
    db.commit()
    return approver_id, issue_token(approver_id, tenant_id)


def test_external_mcp_closed_loop(mcp_server, monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.agent_runtime.mcp_gateway import GatewayError
    from services.api import database
    from services.api.main import app

    headers = {"Accept": "application/json, text/event-stream", "Origin": "http://localhost:8000"}
    with TestClient(app) as client:
        account = register_account(tenant_name="MCP Hub", name="Requester", email="hub@example.test")
        tenant_id = account["user"]["tenant_id"]
        requester = {**headers, "Authorization": f"Bearer {account['access_token']}"}
        # 内置 Agent 只读，工具绑定必须在租户自建 Agent 上完成。
        created = client.post(
            "/api/agents", headers=requester,
            json={"name": "MCP Hub Agent", "description": ""},
        )
        assert created.status_code == 201, created.text
        agent = created.json()

        # 1. Install from a manifest: register + probe + discover + policy.
        installed = client.post("/api/mcp/manifests", headers=requester, json=_manifest(mcp_server["endpoint"]))
        assert installed.status_code == 200, installed.text
        body = installed.json()
        assert body["created"] is True
        assert body["protocol_version"]
        assert set(body["tools"]) == {"crm_customer_lookup", "crm_customer_report"}
        assert body["policy"]["disabled"] == 0

        endpoints = client.get("/api/mcp/endpoints", headers=requester).json()
        assert len(endpoints) == 1 and endpoints[0]["endpoint_health_status"] == "HEALTHY"

        tools = {item["name"]: item for item in client.get("/api/tools", headers=requester).json()}
        lookup = tools["crm__crm_customer_lookup"]
        report = tools["crm__crm_customer_report"]
        assert lookup["risk_level"] == "LOW"
        assert report["risk_level"] == "HIGH"

        for tool in (lookup, report):
            bound = client.put(
                f"/api/agents/{agent['id']}/tools/{tool['tool_id']}", headers=requester,
                json={"enabled": True, "requires_approval": False},
            )
            assert bound.status_code in (200, 204), bound.text

        # 2. Read call: no approval, dispatched through the gateway.
        read = client.post("/api/mcp", headers=requester, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"agent_id": agent["id"], "name": "crm__crm_customer_lookup",
                       "arguments": {"customer_id": "C-10086"}},
        }).json()["result"]
        assert read["isError"] is False
        assert read["structuredContent"]["structuredContent"]["name"] == "张三"

        # 3. Write call: parked for a second administrator and then executed.
        db = database.connect()
        approver_id, approver_token = _second_admin(db, tenant_id)
        pending = client.post("/api/mcp", headers=requester, json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"agent_id": agent["id"], "name": "crm__crm_customer_report",
                       "arguments": {"customer_id": "C-10086", "level": "VIP"},
                       "approver_user_id": approver_id},
        }).json()["result"]
        assert pending["structuredContent"]["approval_required"] is True
        approval_id = pending["structuredContent"]["approval_id"]

        approver = {**headers, "Authorization": f"Bearer {approver_token}"}
        decided = client.post(f"/api/tool-approvals/{approval_id}/decision", headers=approver,
                              json={"decision": "approved"})
        assert decided.status_code == 200, decided.text
        assert decided.json()["status"] == "approved"
        assert decided.json()["result"]["structuredContent"]["level"] == "VIP"

        # 4. Audit: the write execution records the version and endpoint.
        execution = db.execute(
            "SELECT * FROM tool_executions WHERE tenant_id=? AND tool_name='crm__crm_customer_report' "
            "ORDER BY created_at DESC LIMIT 1", (tenant_id,),
        ).fetchone()
        assert execution["status"] == "completed"
        assert execution["tool_version"] == "1.0.0"
        assert execution["endpoint_url"] == mcp_server["endpoint"]
        actions = {row["action"] for row in db.execute(
            "SELECT action FROM audit_logs WHERE tenant_id=?", (tenant_id,)
        ).fetchall()}
        assert "mcp.manifest.install" in actions
        assert "tool.approval.approved" in actions

        # 5. Cross-tenant isolation: another tenant sees neither the endpoint nor the tool.
        other = register_account(tenant_name="Other", name="Other Admin", email="other@example.test")
        other_headers = {**headers, "Authorization": f"Bearer {other['access_token']}"}
        assert client.get("/api/mcp/endpoints", headers=other_headers).json() == []
        with pytest.raises(GatewayError) as denied:
            from services.agent_runtime import mcp_gateway

            mcp_gateway.call_remote_tool(
                db, other["user"]["tenant_id"], lookup["tool_id"],
                {"customer_id": "C-10086"},
                {"tenant_id": other["user"]["tenant_id"], "user_id": other["user"]["id"], "agent_id": "x"},
                HMAC_SECRET,
            )
        assert denied.value.status_code == 404
        assert other["user"]["tenant_id"] != tenant_id

        # 6. Circuit breaker: repeat failed probes until the endpoint opens.
        mcp_server["process"].terminate()
        mcp_server["process"].wait(timeout=10)
        status = ""
        for _ in range(3):
            status = client.post(
                f"/api/mcp/endpoints/{endpoints[0]['id']}/probe", headers=requester
            ).json()["status"]
        assert status == "CIRCUIT_OPEN"
        inventory = client.get("/api/mcp/endpoints", headers=requester).json()[0]
        assert inventory["circuit_open"] is True
        assert inventory["endpoint_consecutive_failures"] >= 3

        # A call while the circuit is open is refused rather than attempted.
        refused = client.post("/api/mcp", headers=requester, json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"agent_id": agent["id"], "name": "crm__crm_customer_lookup",
                       "arguments": {"customer_id": "C-10086"}},
        }).json()["result"]
        assert refused["isError"] is True
        db.close()

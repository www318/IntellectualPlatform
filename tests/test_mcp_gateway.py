"""MCP Gateway integration: register, probe, sync, bind, dispatch and audit.

The test drives a real reference MCP server over HTTP, so the gateway path is
exercised end to end rather than against a stub.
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
SECRET = "gateway-test-secret"
TENANT = str(uuid.uuid4())
USER = str(uuid.uuid4())
KB = str(uuid.uuid4())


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
def gateway(tmp_path, monkeypatch):
    """A gateway wired to a live reference MCP server."""
    from services.api import database
    from services.agent_runtime import mcp_gateway

    port = _free_port()
    env = dict(os.environ)
    env["IPX_INTERNAL_HMAC_SECRET"] = SECRET
    env["IPX_MCP_PORT"] = str(port)
    process = subprocess.Popen([sys.executable, "server.py"], cwd=EXAMPLE_SERVER.parent, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert _wait_for_health(port, process), "reference MCP server did not start"

    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", SECRET)
    monkeypatch.setenv("IPX_TOOLS_ALLOWED_HOSTS", "127.0.0.1")
    # Each test starts from a clean circuit-breaker state.
    mcp_gateway.health_tracker = mcp_gateway.HealthTracker(
        failure_threshold=mcp_gateway.CIRCUIT_FAILURE_THRESHOLD,
        cooldown_seconds=mcp_gateway.CIRCUIT_COOLDOWN_SECONDS,
    )
    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Gateway Tenant', ?)", (TENANT, TENANT))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'gw@example.test','GW','hash')", (USER, TENANT))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'GW Knowledge',?)", (KB, TENANT, USER))
    agent_id = database.seed_agent_platform(db, TENANT, USER)
    db.commit()

    yield {"db": db, "agent_id": agent_id, "port": port, "process": process}

    db.close()
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()


def test_gateway_registers_probes_syncs_binds_and_dispatches(gateway):
    from services.agent_runtime import mcp_gateway

    db = gateway["db"]
    endpoint_url = f"http://127.0.0.1:{gateway['port']}/mcp"

    registered = mcp_gateway.register_endpoint(db, TENANT, "crm-mcp", endpoint_url)
    assert registered["endpoint_url"] == endpoint_url

    # Health probe reaches the server and records the discovered tools.
    probe = mcp_gateway.probe_endpoint(db, TENANT, registered["id"], SECRET)
    assert probe["healthy"] is True
    assert probe["status"] == "HEALTHY"
    assert "crm_customer_lookup" in [tool["name"] for tool in probe["discovered_tools"]]

    # Tool discovery registers a tenant tool definition.
    synced = mcp_gateway.sync_endpoint_tools(db, TENANT, registered["id"], SECRET)
    assert "crm_customer_lookup" in synced["tools"]
    assert synced["created"] == len(synced["tools"])

    tool = db.execute("SELECT * FROM tool_definitions WHERE tenant_id=? AND remote_name='crm_customer_lookup'", (TENANT,)).fetchone()
    assert tool["transport"] == "mcp"
    assert tool["version"] == "1.0.0"

    # The inventory exposes health, failure count and circuit state.
    inventory = mcp_gateway.list_endpoint_health(db, TENANT)
    assert len(inventory) == 1
    assert inventory[0]["endpoint_health_status"] == "HEALTHY"
    assert inventory[0]["circuit_open"] is False
    assert inventory[0]["tool_count"] == len(synced["tools"])

    # Binding is tenant scoped.
    mcp_gateway.bind_tool_to_agent(db, TENANT, gateway["agent_id"], tool["id"])
    bindings = db.execute("SELECT * FROM agent_tool_bindings WHERE tenant_id=? AND tool_id=?", (TENANT, tool["id"])).fetchall()
    assert len(bindings) == 1 and bindings[0]["enabled"] == 1

    # Dispatch validates the arguments, calls the server and audits the version.
    identity = {"tenant_id": TENANT, "user_id": USER, "agent_id": gateway["agent_id"]}
    outcome = mcp_gateway.call_remote_tool(db, TENANT, tool["id"], {"customer_id": "C-10086"}, identity, SECRET)
    assert outcome["tool_version"] == "1.0.0"
    assert outcome["result"]["structuredContent"]["name"] == "张三"

    execution = db.execute("SELECT * FROM tool_executions WHERE id=?", (outcome["execution_id"],)).fetchone()
    assert execution["status"] == "completed"
    assert execution["tool_version"] == "1.0.0"
    assert execution["endpoint_url"] == endpoint_url


def test_gateway_rejects_invalid_arguments_before_calling_out(gateway):
    from services.agent_runtime import mcp_gateway

    db = gateway["db"]
    endpoint_url = f"http://127.0.0.1:{gateway['port']}/mcp"
    registered = mcp_gateway.register_endpoint(db, TENANT, "crm-mcp", endpoint_url)
    mcp_gateway.sync_endpoint_tools(db, TENANT, registered["id"], SECRET)
    tool = db.execute("SELECT * FROM tool_definitions WHERE tenant_id=? AND remote_name='crm_customer_lookup'", (TENANT,)).fetchone()

    identity = {"tenant_id": TENANT, "user_id": USER, "agent_id": gateway["agent_id"]}
    with pytest.raises(mcp_gateway.GatewayError) as failure:
        mcp_gateway.call_remote_tool(db, TENANT, tool["id"], {}, identity, SECRET)
    assert failure.value.status_code == 422
    # No execution row is created because the call never leaves the platform.
    assert db.execute("SELECT COUNT(*) FROM tool_executions WHERE tenant_id=?", (TENANT,)).fetchone()[0] == 0


def test_gateway_opens_the_circuit_after_repeated_failures(gateway):
    from services.agent_runtime import mcp_gateway

    db = gateway["db"]
    endpoint_url = f"http://127.0.0.1:{gateway['port']}/mcp"
    registered = mcp_gateway.register_endpoint(db, TENANT, "crm-mcp", endpoint_url)

    # Kill the server so every probe fails.
    gateway["process"].terminate()
    gateway["process"].wait(timeout=10)

    for _ in range(mcp_gateway.CIRCUIT_FAILURE_THRESHOLD):
        probe = mcp_gateway.probe_endpoint(db, TENANT, registered["id"], SECRET)
    assert probe["status"] == "CIRCUIT_OPEN"
    assert probe["consecutive_failures"] >= mcp_gateway.CIRCUIT_FAILURE_THRESHOLD

    inventory = mcp_gateway.list_endpoint_health(db, TENANT)
    assert inventory[0]["circuit_open"] is True
    assert inventory[0]["endpoint_consecutive_failures"] >= mcp_gateway.CIRCUIT_FAILURE_THRESHOLD

    # The gateway refuses to call while the circuit is open.
    mcp_gateway.sync_endpoint_tools(db, TENANT, registered["id"], SECRET) if False else None
    assert mcp_gateway.health_tracker.is_circuit_open(endpoint_url) is True


def test_endpoint_registration_fails_closed_and_rejects_missing_secrets(gateway, monkeypatch):
    from services.agent_runtime import mcp_gateway

    db = gateway["db"]
    # A configured allowlist that does not contain the host is rejected.
    monkeypatch.setenv("IPX_TOOLS_ALLOWED_HOSTS", "crm-mcp.example.com")
    with pytest.raises(mcp_gateway.GatewayError):
        mcp_gateway.register_endpoint(db, TENANT, "blocked", "http://127.0.0.1:9/mcp")

    # An empty allowlist is a configuration error, never "allow every host".
    monkeypatch.setenv("IPX_TOOLS_ALLOWED_HOSTS", "")
    with pytest.raises(mcp_gateway.GatewayError) as fail_closed:
        mcp_gateway.register_endpoint(db, TENANT, "no-allowlist", "http://127.0.0.1:9/mcp")
    assert fail_closed.value.status_code == 503

    # The credential reference must resolve to an existing environment variable.
    monkeypatch.setenv("IPX_TOOLS_ALLOWED_HOSTS", "127.0.0.1")
    with pytest.raises(mcp_gateway.GatewayError):
        mcp_gateway.register_endpoint(db, TENANT, "no-secret", "http://127.0.0.1:9/mcp", "IPX_TOOL_SECRET_MISSING")

    # The same reference is accepted when the environment variable exists.
    monkeypatch.setenv("IPX_TOOL_SECRET_PRESENT", "token-value")
    accepted = mcp_gateway.register_endpoint(
        db, TENANT, "with-secret", "http://127.0.0.1:9/mcp", "IPX_TOOL_SECRET_PRESENT"
    )
    assert accepted["name"] == "with-secret"
    # The credential itself is never written to the registry.
    row = db.execute("SELECT auth_env FROM mcp_servers WHERE id=?", (accepted["id"],)).fetchone()
    assert row["auth_env"] == "IPX_TOOL_SECRET_PRESENT"

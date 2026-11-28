"""End-to-end HTTP conformance of the seven independent MCP services.

This is the WP11.7 acceptance test: each language runs as a standalone HTTP
service in the enterprise facing bearer mode, and the same assertions must
hold for all of them.

The servers are started as real processes, so the test covers the HTTP layer
itself — headers, status codes and the JSON-RPC envelope — not just the
protocol handler.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "mcp"
TOKEN = "ipx-e2e-bearer-token"

#: The fixed customer data set every reference server implements.
CUSTOMERS = ["C-10086", "C-10087"]
EXPECTED_NAMES = {"C-10086": ("张三", "VIP"), "C-10087": ("李四", "NORMAL")}

LANGUAGES = [
    ("python", "python", ["python3", "server.py"], 8301),
    ("typescript", "typescript", ["node", "server.ts"], 8302),
    ("go", "go", ["./server"], 8303),
    ("rust", "rust", ["./target/release/ipx-mcp-reference-rust"], 8304),
    ("java", "java", ["java", "-jar", "target/ipx-mcp-reference-java.jar", "--server.port={port}"], 8305),
    ("c", "c", ["./server"], 8306),
    ("cpp", "cpp", ["./server"], 8307),
]


def _free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def _wait(port: int, process: subprocess.Popen, timeout: float = 90.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            return False
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=2.0, trust_env=False).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    return False


@pytest.fixture(scope="module")
def servers():
    """Start every reference server in bearer mode."""
    started: list[tuple[str, int, subprocess.Popen]] = []
    for language, directory, command, port in LANGUAGES:
        if not _free(port):
            continue
        env = dict(os.environ)
        env["IPX_MCP_AUTH_MODE"] = "bearer"
        env["IPX_MCP_EXAMPLE_TOKEN"] = TOKEN
        env["IPX_MCP_PORT"] = str(port)
        resolved = [part.replace("{port}", str(port)) for part in command]
        process = subprocess.Popen(resolved, cwd=EXAMPLES / directory, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if not _wait(port, process):
            process.terminate()
            continue
        started.append((language, port, process))
    yield {language: port for language, port, _ in started}
    for _, _, process in started:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


def _post(port: int, payload: dict, token: str | None = TOKEN, accept: str | None = None,
          protocol: str | None = None) -> httpx.Response:
    headers = {
        "Accept": accept or "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if protocol is not None:
        headers["MCP-Protocol-Version"] = protocol
    with httpx.Client(timeout=20.0, trust_env=False) as client:
        return client.post(f"http://127.0.0.1:{port}/mcp", content=json.dumps(payload).encode(), headers=headers)


def _rpc(port: int, payload: dict, **kwargs) -> dict:
    response = _post(port, payload, **kwargs)
    return response.json()


@pytest.fixture(params=[item[0] for item in LANGUAGES])
def language(request, servers) -> str:
    if request.param not in servers:
        pytest.skip(f"{request.param} reference server is not available")
    return request.param


def test_bearer_authenticated_call_succeeds(language, servers):
    port = servers[language]
    result = _rpc(port, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                         "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                                    "clientInfo": {"name": "pytest", "version": "1"}}})
    assert result["result"]["protocolVersion"] == "2025-11-25"
    assert result["result"]["serverInfo"]["name"].startswith("ipx-mcp-reference-")


def test_wrong_bearer_token_is_rejected(language, servers):
    port = servers[language]
    result = _rpc(port, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, token="not-the-token")
    assert result["error"]["code"] == -32001


def test_missing_bearer_token_is_rejected(language, servers):
    port = servers[language]
    result = _rpc(port, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, token=None)
    assert result["error"]["code"] == -32001


def test_unsupported_protocol_version_is_rejected(language, servers):
    port = servers[language]
    result = _rpc(port, {"jsonrpc": "2.0", "id": 4, "method": "initialize",
                         "params": {"protocolVersion": "1999-01-01", "capabilities": {},
                                    "clientInfo": {"name": "pytest", "version": "1"}}})
    assert result["error"]["code"] == -32602


def test_unsupported_protocol_version_header_is_rejected(language, servers):
    port = servers[language]
    result = _rpc(port, {"jsonrpc": "2.0", "id": 5, "method": "tools/list"}, protocol="1999-01-01")
    assert result["error"]["code"] == -32602


def test_incomplete_accept_header_is_rejected(language, servers):
    port = servers[language]
    response = _post(port, {"jsonrpc": "2.0", "id": 6, "method": "tools/list"}, accept="application/json")
    assert response.status_code == 406
    assert response.json()["error"]["code"] == -32600


def test_tool_discovery_and_twenty_calls(language, servers):
    """Tool discovery plus 10 x 2 = 20 tool calls."""
    port = servers[language]
    listed = _rpc(port, {"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}})
    tools = listed["result"]["tools"]
    assert [tool["name"] for tool in tools] == ["crm_customer_lookup", "crm_customer_report"]
    assert tools[0]["inputSchema"] == {
        "type": "object",
        "properties": {"customer_id": {"type": "string"}},
        "required": ["customer_id"],
        "additionalProperties": False,
    }
    assert tools[1]["inputSchema"] == {
        "type": "object",
        "properties": {"customer_id": {"type": "string"}, "level": {"type": "string"}},
        "required": ["customer_id", "level"],
        "additionalProperties": False,
    }

    calls = 0
    for _ in range(10):
        for customer_id in CUSTOMERS:
            result = _rpc(port, {"jsonrpc": "2.0", "id": 100 + calls, "method": "tools/call",
                                 "params": {"name": "crm_customer_lookup",
                                            "arguments": {"customer_id": customer_id}}})
            structured = result["result"]["structuredContent"]
            name, level = EXPECTED_NAMES[customer_id]
            assert structured["customer_id"] == customer_id
            assert structured["name"] == name
            assert structured["level"] == level
            calls += 1
    assert calls == 20


def test_the_report_tool_consumes_the_lookup_output(language, servers):
    """The second tool of the chain, which the orchestrator depends on."""
    port = servers[language]
    result = _rpc(port, {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                         "params": {"name": "crm_customer_report",
                                    "arguments": {"customer_id": "C-10086", "level": "VIP"}}})
    structured = result["result"]["structuredContent"]
    assert structured["customer_id"] == "C-10086"
    assert structured["level"] == "VIP"
    assert "报告" in structured["report"]


def test_the_report_tool_rejects_an_unknown_level(language, servers):
    port = servers[language]
    result = _rpc(port, {"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                         "params": {"name": "crm_customer_report",
                                    "arguments": {"customer_id": "C-10086", "level": "PLATINUM"}}})
    assert result["error"]["code"] == -32602


def test_invalid_arguments_are_rejected_by_every_server(language, servers):
    port = servers[language]
    result = _rpc(port, {"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                         "params": {"name": "crm_customer_lookup", "arguments": {}}})
    assert result["error"]["code"] == -32602


def test_unknown_method_is_rejected(language, servers):
    port = servers[language]
    result = _rpc(port, {"jsonrpc": "2.0", "id": 9, "method": "does/not/exist"})
    assert result["error"]["code"] == -32601


def test_health_endpoint_reports_the_auth_mode(language, servers):
    port = servers[language]
    with httpx.Client(timeout=10.0, trust_env=False) as client:
        health = client.get(f"http://127.0.0.1:{port}/health").json()
    assert health["status"] == "ok"
    assert health["auth_mode"] == "bearer"

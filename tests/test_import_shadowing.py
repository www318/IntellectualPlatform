"""Guard that every remote MCP call goes through the gateway.

The approval endpoints and the ``/api/mcp`` JSON-RPC endpoint used to import the
raw client and call it directly, which skipped argument schema validation, the
circuit breaker and the audited tool version. These tests pin the single
dispatch entry point so that regression cannot come back quietly.
"""
from __future__ import annotations

import ast
import inspect
import pathlib

from services.agent_runtime import mcp_gateway
from services.api.routers import agent as agent_routes
from services.api.routers import mcp as mcp_routes

ROOT = pathlib.Path(__file__).resolve().parents[1]
CALL_SOURCES = sorted((ROOT / "services/api/routers").glob("*.py")) + [
    ROOT / "services/agent_runtime/execution.py",
    ROOT / "services/approval_workflow/activities.py",
]


def test_routers_dispatch_through_the_gateway():
    assert agent_routes.dispatch_remote_tool is mcp_gateway.dispatch_remote_tool
    assert mcp_routes.dispatch_remote_tool is mcp_gateway.dispatch_remote_tool
    assert not hasattr(agent_routes, "call_remote_tool")
    assert not hasattr(mcp_routes, "call_remote_tool")


def test_dispatch_signature_is_stable():
    signature = inspect.signature(mcp_gateway.dispatch_remote_tool)
    assert list(signature.parameters) == [
        "db", "tenant_id", "tool_row", "arguments", "identity", "secret", "execution_id",
    ]
    assert not inspect.iscoroutinefunction(mcp_gateway.dispatch_remote_tool)


def test_no_router_or_activity_calls_the_raw_client():
    """Only ``remote_mcp`` may talk to a remote server; everything else dispatches."""
    for source in CALL_SOURCES:
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "services.agent_runtime.mcp_client":
                imported = {alias.name for alias in node.names}
                assert "call_tool" not in imported, f"{source.name} imports the raw MCP client"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "call_tool", f"{source.name} calls the raw MCP client"

"""Guard against import shadowing across the API routers.

Two different callables used to be imported under the name ``call_remote_tool``:
the async remote MCP client and the synchronous gateway dispatcher. The later
import silently shadowed the earlier one, so the approval execution path would
have called the wrong function with the wrong signature.

Since the routes moved out of one module into ``services/api/routers``, the guard
now walks every module that calls either name instead of only ``main.py``.
"""
from __future__ import annotations

import inspect
import pathlib

from services.agent_runtime import mcp_gateway, mcp_client
from services.api.routers import agent as agent_routes
from services.api.routers import mcp as mcp_routes

ROUTER_DIR = pathlib.Path(__file__).resolve().parents[1] / "services/api/routers"
CALL_SOURCES = sorted(ROUTER_DIR.glob("*.py")) + [
    pathlib.Path(__file__).resolve().parents[1] / "services/agent_runtime/execution.py"
]


def test_remote_tool_names_are_not_shadowed():
    """The approval path and the gateway path must call different functions."""
    assert agent_routes.call_remote_tool is mcp_client.call_tool
    assert mcp_routes.call_remote_tool is mcp_client.call_tool
    assert mcp_gateway.call_remote_tool is not mcp_client.call_tool


def test_the_two_callers_keep_their_own_signatures():
    """Guard the exact call shapes used by the two execution paths."""
    remote = inspect.signature(mcp_client.call_tool)
    assert list(remote.parameters) == ["endpoint_url", "tool_name", "arguments", "auth_env", "protocol"]
    assert inspect.iscoroutinefunction(mcp_client.call_tool)

    gateway = inspect.signature(mcp_gateway.call_remote_tool)
    assert list(gateway.parameters) == ["db", "tenant_id", "tool_id", "arguments", "identity", "secret", "run_id"]
    assert not inspect.iscoroutinefunction(mcp_gateway.call_remote_tool)


def test_every_call_site_matches_its_function_signature():
    """Every call of either name must pass the arguments that name expects."""
    import ast

    expected = {
        "call_remote_tool": ["endpoint_url", "tool_name", "arguments", "auth_env", "protocol"],
        "call_endpoint_tool": ["db", "tenant_id", "tool_id", "arguments", "identity", "secret", "run_id"],
    }
    checked = 0
    for source in CALL_SOURCES:
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            name = node.func.id
            if name not in expected:
                continue
            checked += 1
            assert len(node.args) == len(expected[name]), (
                f"{source.name}: {name} called with {len(node.args)} arguments, "
                f"expected {len(expected[name])}"
            )
    assert checked >= 3, "the guard must find every call site"

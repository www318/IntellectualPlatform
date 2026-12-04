"""MCP 客户端：JSON 与 SSE 两种响应都必须被正确解析。"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from services.agent_runtime.mcp_client import _post


def _run(handler) -> tuple[dict, str | None]:
    async def execute():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await _post(client, "https://mcp.example.test/mcp", {"jsonrpc": "2.0"}, {})

    return asyncio.run(execute())


def test_post_accepts_json_response():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json", "mcp-session-id": "s-1"},
            json={"jsonrpc": "2.0", "id": 1, "result": {"tools": []}},
        )

    result, session = _run(handler)
    assert result == {"tools": []}
    assert session == "s-1"


def test_post_accepts_sse_response():
    def handler(request: httpx.Request) -> httpx.Response:
        body = "event: message\ndata: " + json.dumps(
            {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}
        ) + "\n\n"
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=body.encode(),
        )

    result, session = _run(handler)
    assert result == {"ok": True}
    assert session is None


def test_post_rejects_unknown_content_type():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"nope")

    with pytest.raises(RuntimeError, match="Unsupported MCP response content type"):
        _run(handler)


def test_post_rejects_empty_sse_response():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b"event: ping\n\n",
        )

    with pytest.raises(RuntimeError, match="did not contain a JSON-RPC data event"):
        _run(handler)

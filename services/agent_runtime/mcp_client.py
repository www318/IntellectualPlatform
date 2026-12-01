from __future__ import annotations

import os
import json
import time
import uuid
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

import httpx

from services.observability import record_exception, span

PROTOCOL_VERSION = "2025-11-25"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def validate_server_url(endpoint_url: str) -> str:
    parsed = urlparse(endpoint_url)
    allowed_hosts = {host.strip().lower() for host in os.getenv("IPX_MCP_ALLOWED_HOSTS", "").split(",") if host.strip()}
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("MCP endpoint must be an absolute HTTP(S) URL without user info or fragment")
    if parsed.hostname.lower() not in allowed_hosts:
        raise ValueError("MCP endpoint host is not in IPX_MCP_ALLOWED_HOSTS")
    if parsed.scheme != "https" and os.getenv("IPX_ENV", "development") != "development":
        raise ValueError("External MCP endpoints must use HTTPS outside development")
    return parsed.hostname.lower()


def _headers(auth_env: str = "", protocol: str | None = None, session_id: str | None = None) -> dict[str, str]:
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if protocol:
        headers["MCP-Protocol-Version"] = protocol
    if session_id:
        headers["MCP-Session-Id"] = session_id
    if auth_env:
        if not auth_env.startswith("IPX_MCP_TOKEN_"):
            raise ValueError("External MCP auth must reference an IPX_MCP_TOKEN_* environment variable")
        token = os.getenv(auth_env)
        if not token:
            raise RuntimeError(f"The configured MCP credential environment variable {auth_env} is empty")
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def _post(client: httpx.AsyncClient, endpoint_url: str, payload: dict[str, Any], headers: dict[str, str]) -> tuple[dict[str, Any], str | None]:
    response = await client.post(endpoint_url, json=payload, headers=headers)
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise RuntimeError("MCP server response exceeds the 2 MiB limit")
    response.raise_for_status()
    if "application/json" not in response.headers.get("content-type", ""):
        raise RuntimeError("MCP server must return application/json; SSE responses are not supported by this client")
    content_type = response.headers.get("content-type", "")
    if "application/json" in content_type:
        body = response.json()
    elif "text/event-stream" in content_type:
        data = [line[6:].strip() for line in response.text.splitlines() if line.startswith("data:") and line[6:].strip()]
        if not data:
            raise RuntimeError("MCP SSE response did not contain a JSON-RPC data event")
        body = json.loads(data[-1])
    else:
        raise RuntimeError(f"Unsupported MCP response content type: {content_type}")
    if not isinstance(body, dict):
        raise RuntimeError("MCP server returned a non-object JSON-RPC response")
    if body.get("error"):
        raise RuntimeError(f"Remote MCP error: {body['error'].get('message', 'request failed')}")
    return body.get("result", {}), response.headers.get("MCP-Session-Id")


async def call_ipx_tool(
    endpoint_url: str,
    tenant_id: str,
    user_id: str,
    agent_id: str,
    secret: str,
    tool_name: str,
    arguments: dict[str, Any],
    approval_id: str = "",
    on_progress: Callable[[str], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Call the private IPX MCP endpoint with a signed identity chain.

    The signature covers tenant, user, agent and approval, so the server can
    trust the identity it scopes by instead of trusting unsigned headers.

    When ``on_progress`` is given the client also opens the server's
    notification stream and asks for a progress token: the tool may then
    report its answer while it is still being written. The returned result is
    the same either way.
    """
    import asyncio
    from contextlib import AsyncExitStack

    from services.mcp_server.auth import McpContext, sign_headers

    parsed = urlparse(endpoint_url)
    path = parsed.path or "/mcp"
    if not parsed.hostname or parsed.scheme not in {"http", "https"}:
        raise ValueError("IPX MCP endpoint must be an absolute HTTP(S) URL")
    timeout = httpx.Timeout(15.0, connect=3.0)
    # A streaming tool can take as long as the model needs; the per-read
    # timeout is what matters there, not the whole call.
    stream_timeout = httpx.Timeout(120.0, connect=3.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        session_id = None
        protocol = None

        def signed_headers(raw: bytes, negotiated: str | None = None, method: str = "POST") -> dict[str, str]:
            timestamp, nonce = str(int(time.time())), str(uuid.uuid4())
            context = McpContext(tenant_id, user_id, agent_id, approval_id, timestamp, nonce)
            headers = {
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                **sign_headers(secret, context, method, path, raw),
            }
            if negotiated:
                headers["MCP-Protocol-Version"] = negotiated
            if session_id:
                headers["MCP-Session-Id"] = session_id
            return headers

        def notification_headers() -> dict[str, str]:
            timestamp, nonce = str(int(time.time())), str(uuid.uuid4())
            context = McpContext(tenant_id, user_id, agent_id, approval_id, timestamp, nonce)
            headers = {
                "Accept": "text/event-stream",
                **sign_headers(secret, context, "GET", path, b""),
            }
            if protocol:
                headers["MCP-Protocol-Version"] = protocol
            if session_id:
                headers["MCP-Session-Id"] = session_id
            return headers

        async def post(payload: dict[str, Any], request_timeout=None):
            nonlocal session_id
            raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            headers = signed_headers(raw, protocol)
            response = await client.post(endpoint_url, content=raw, headers=headers, timeout=request_timeout)
            session_id = response.headers.get("MCP-Session-Id", session_id)
            response.raise_for_status()
            if "application/json" in response.headers.get("content-type", ""):
                result = response.json()
            else:
                events = [line[6:].strip() for line in response.text.splitlines() if line.startswith("data:") and line[6:].strip()]
                if not events:
                    raise RuntimeError("IPX MCP response is missing a JSON-RPC result")
                result = json.loads(events[-1])
            if result.get("error"):
                raise RuntimeError(result["error"].get("message", "IPX MCP call failed"))
            return result.get("result", {})

        async def read_progress(response: httpx.Response) -> None:
            """Relay the server's progress notifications to the caller."""
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                body = line[6:].strip()
                if not body:
                    continue
                try:
                    message = json.loads(body)
                except json.JSONDecodeError:
                    continue
                if message.get("method") != "notifications/progress":
                    continue
                params = message.get("params") or {}
                text = params.get("message")
                if text and on_progress is not None:
                    await on_progress(str(text))

        async def post_streaming(payload: dict[str, Any]):
            """POST that reads the answer while the server is still writing it.

            The MCP server runs in stateless mode: it has no long-lived
            notification stream, so progress notifications are tied to the
            request and arrive on this very response.
            """
            nonlocal session_id
            raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            headers = signed_headers(raw, protocol)
            result: dict[str, Any] | None = None
            async with client.stream(
                "POST", endpoint_url, content=raw, headers=headers, timeout=stream_timeout
            ) as response:
                session_id = response.headers.get("MCP-Session-Id", session_id)
                response.raise_for_status()
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    body = json.loads(await response.aread())
                    if body.get("error"):
                        raise RuntimeError(body["error"].get("message", "IPX MCP call failed"))
                    return body.get("result", {})
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    body = line[6:].strip()
                    if not body:
                        continue
                    try:
                        message = json.loads(body)
                    except json.JSONDecodeError:
                        continue
                    if message.get("method") == "notifications/progress":
                        params = message.get("params") or {}
                        piece = params.get("message")
                        if piece and on_progress is not None:
                            await on_progress(str(piece))
                        continue
                    if "result" in message or "error" in message:
                        result = message
            if result is None:
                raise RuntimeError("IPX MCP response is missing a JSON-RPC result")
            if result.get("error"):
                raise RuntimeError(result["error"].get("message", "IPX MCP call failed"))
            return result.get("result", {})

        initialized = await post({"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "initialize",
                                  "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                             "clientInfo": {"name": "ipx-agent-runtime", "version": "0.1.0"}}})
        protocol = initialized.get("protocolVersion", PROTOCOL_VERSION)
        raw = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}, separators=(",", ":")).encode()
        ack_headers = signed_headers(raw, protocol)
        ack = await client.post(endpoint_url, content=raw, headers=ack_headers)
        ack.raise_for_status()

        params: dict[str, Any] = {"name": tool_name, "arguments": arguments}
        if on_progress is not None:
            # Ask for progress notifications; the server only sends them when
            # the request carries a token.
            params["_meta"] = {"progressToken": str(uuid.uuid4())}
        response = await post_streaming(
            {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "tools/call", "params": params}
        )
        if response.get("isError"):
            raise RuntimeError("IPX MCP tool execution failed")
        payload = response.get("structuredContent")
        if isinstance(payload, dict):
            return payload
        content = response.get("content", [])
        for block in content:
            if block.get("type") == "text":
                return json.loads(block.get("text", "{}"))
        return response


async def discover_tools(endpoint_url: str, auth_env: str = "") -> tuple[str, list[dict[str, Any]]]:
    timeout = httpx.Timeout(12.0, connect=4.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        init, session = await _post(client, endpoint_url, {
            "jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "initialize",
            "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": {"name": "ipx-tool-platform", "version": "0.1.0"}},
        }, _headers(auth_env))
        negotiated = init.get("protocolVersion", PROTOCOL_VERSION)
        await client.post(endpoint_url, json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=_headers(auth_env, negotiated, session))
        result, _ = await _post(client, endpoint_url, {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "tools/list", "params": {}}, _headers(auth_env, negotiated, session))
    tools = result.get("tools")
    if not isinstance(tools, list):
        raise RuntimeError("MCP tools/list response did not contain a tools array")
    normalized = []
    for tool in tools:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not isinstance(tool.get("inputSchema"), dict):
            raise RuntimeError("MCP server advertised an invalid tool definition")
        if len(tool["name"]) > 128 or tool["inputSchema"].get("type") != "object":
            raise RuntimeError("MCP tool name/schema is not supported")
        normalized.append(tool)
    return negotiated, normalized


async def call_tool(endpoint_url: str, tool_name: str, arguments: dict[str, Any], auth_env: str = "", protocol: str = PROTOCOL_VERSION) -> dict[str, Any]:
    with span("ipx.mcp.tool_call", {
        "ipx.mcp.tool": tool_name,
        "ipx.mcp.protocol": protocol,
        # 只记录主机名：完整 URL 可能带路径参数，不适合作为 trace 属性。
        "ipx.mcp.endpoint_host": urlparse(endpoint_url).hostname or "",
    }) as current:
        try:
            timeout = httpx.Timeout(20.0, connect=4.0)
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as client:
                initialized, session = await _post(client, endpoint_url, {
                    "jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "initialize",
                    "params": {"protocolVersion": protocol, "capabilities": {}, "clientInfo": {"name": "ipx-tool-platform", "version": "0.1.0"}},
                }, _headers(auth_env))
                negotiated = initialized.get("protocolVersion", protocol)
                await client.post(endpoint_url, json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=_headers(auth_env, negotiated, session))
                payload = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "tools/call", "params": {"name": tool_name, "arguments": arguments}}
                result, _ = await _post(client, endpoint_url, payload, _headers(auth_env, negotiated, session))
            if result.get("isError"):
                raise RuntimeError("Remote MCP tool returned an execution error")
            if current is not None:
                current.set_attribute("ipx.mcp.protocol", negotiated)
            return result
        except Exception as error:
            record_exception(current, error)
            raise

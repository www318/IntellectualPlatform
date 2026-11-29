"""Remote MCP client with signed tenant context, health probing and circuit breaking.

This is the platform side of the IPX MCP Tool Protocol v1. It talks to any
language implementation of the protocol — the reference servers under
``examples/mcp`` and enterprise MCP servers alike.

Responsibilities kept here on purpose:

* sign every request with the full identity chain (``ipx-mcp-context-v1``)
* validate arguments against the tool JSON Schema *before* calling out
* remember endpoint health and open a circuit after repeated failures
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx

from services.mcp_server.auth import McpContext, sign_headers

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
DEFAULT_TIMEOUT_SECONDS = 20.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

#: Error codes the platform understands on the wire.
ERR_UNAUTHORIZED = -32001
ERR_TOOL_NOT_FOUND = -32002
ERR_CIRCUIT_OPEN = -32004
ERR_APPROVAL_REQUIRED = -32005


class RemoteMcpError(RuntimeError):
    """A remote MCP server rejected or failed the call."""

    def __init__(self, message: str, code: int | None = None, data: Any = None):
        super().__init__(message)
        self.code = code
        self.data = data


class CircuitOpenError(RemoteMcpError):
    """The endpoint circuit is open, so the call was not attempted."""

    def __init__(self, endpoint: str):
        super().__init__(f"circuit is open for endpoint {endpoint}", ERR_CIRCUIT_OPEN)


def validate_endpoint_url(url: str, allowed_hosts: list[str] | None = None) -> str:
    """Reject anything that is not an absolute HTTP(S) URL on an allowed host.

    An empty allowlist is a configuration error, never "allow every host":
    ``IPX_TOOLS_ALLOWED_HOSTS`` being unset must fail closed, otherwise a tenant
    could point the gateway at an arbitrary internal address.
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("MCP endpoint must be an absolute HTTP(S) URL")
    allowed = {host.strip().lower() for host in (allowed_hosts or []) if host.strip()}
    if not allowed:
        raise ValueError("MCP endpoint host allowlist is not configured; set IPX_TOOLS_ALLOWED_HOSTS")
    if parsed.hostname.lower() not in allowed:
        raise ValueError(f"MCP endpoint host is not allowed: {parsed.hostname}")
    return url


def validate_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> None:
    """Minimal JSON Schema validation for object schemas.

    Covers the subset the protocol requires: required properties, unknown
    property rejection, primitive type checks and the common value constraints
    (``enum``, ``pattern``, ``minLength``/``maxLength``, ``minimum``/``maximum``,
    ``minItems``/``maxItems``).
    """
    if not isinstance(arguments, dict):
        raise ValueError("arguments must be an object")
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    for name in required:
        if name not in arguments:
            raise ValueError(f"missing required argument: {name}")
    if schema.get("additionalProperties") is False:
        for name in arguments:
            if name not in properties:
                raise ValueError(f"unexpected argument: {name}")
    for name, value in arguments.items():
        spec = properties.get(name)
        if not spec:
            continue
        _validate_value(name, spec, value)


def _validate_value(name: str, spec: dict[str, Any], value: Any) -> None:
    """Validate one argument against its property schema, recursively."""
    if not isinstance(spec, dict):
        return
    expected = spec.get("type")
    if expected == "string" and not isinstance(value, str):
        raise ValueError(f"argument {name} must be a string")
    if expected == "integer" and (isinstance(value, bool) or not isinstance(value, int)):
        raise ValueError(f"argument {name} must be an integer")
    if expected == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
        raise ValueError(f"argument {name} must be a number")
    if expected == "boolean" and not isinstance(value, bool):
        raise ValueError(f"argument {name} must be a boolean")
    if expected == "array" and not isinstance(value, list):
        raise ValueError(f"argument {name} must be an array")
    if expected == "object" and not isinstance(value, dict):
        raise ValueError(f"argument {name} must be an object")

    allowed = spec.get("enum")
    if isinstance(allowed, list) and allowed and value not in allowed:
        rendered = ", ".join(str(item) for item in allowed)
        raise ValueError(f"argument {name} must be one of: {rendered}")

    if isinstance(value, str):
        min_length = spec.get("minLength")
        if isinstance(min_length, int) and len(value) < min_length:
            raise ValueError(f"argument {name} must contain at least {min_length} characters")
        max_length = spec.get("maxLength")
        if isinstance(max_length, int) and len(value) > max_length:
            raise ValueError(f"argument {name} must contain at most {max_length} characters")
        pattern = spec.get("pattern")
        if isinstance(pattern, str) and pattern:
            try:
                import re

                matches = re.search(pattern, value) is not None
            except re.error:
                matches = True
            if not matches:
                raise ValueError(f"argument {name} must match pattern {pattern}")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = spec.get("minimum")
        if isinstance(minimum, (int, float)) and value < minimum:
            raise ValueError(f"argument {name} must be >= {minimum}")
        maximum = spec.get("maximum")
        if isinstance(maximum, (int, float)) and value > maximum:
            raise ValueError(f"argument {name} must be <= {maximum}")

    if isinstance(value, list):
        min_items = spec.get("minItems")
        if isinstance(min_items, int) and len(value) < min_items:
            raise ValueError(f"argument {name} must contain at least {min_items} items")
        max_items = spec.get("maxItems")
        if isinstance(max_items, int) and len(value) > max_items:
            raise ValueError(f"argument {name} must contain at most {max_items} items")
        item_spec = spec.get("items")
        if isinstance(item_spec, dict):
            for index, item in enumerate(value):
                _validate_value(f"{name}[{index}]", item_spec, item)

    if isinstance(value, dict):
        nested_properties = spec.get("properties") or {}
        if isinstance(nested_properties, dict):
            for nested_name, nested_spec in nested_properties.items():
                if nested_name in value:
                    _validate_value(f"{name}.{nested_name}", nested_spec, value[nested_name])


@dataclass
class EndpointHealth:
    """Health of one registered remote MCP endpoint."""

    endpoint_url: str
    status: str = "UNKNOWN"
    last_checked_at: float = 0.0
    last_error: str = ""
    consecutive_failures: int = 0
    circuit_open_until: float = 0.0
    protocol_version: str = ""
    discovered_tools: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "endpoint_url": self.endpoint_url,
            "status": self.status,
            "last_checked_at": self.last_checked_at,
            "last_error": self.last_error,
            "consecutive_failures": self.consecutive_failures,
            "circuit_open_until": self.circuit_open_until,
            "protocol_version": self.protocol_version,
            "discovered_tools": self.discovered_tools,
        }


class RemoteMcpClient:
    """Talks to one remote MCP endpoint over Streamable HTTP."""

    def __init__(
        self,
        endpoint_url: str,
        secret: str,
        allowed_hosts: list[str] | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        auth_token: str = "",
        auth_header: str = "Authorization",
        auth_scheme: str = "Bearer",
    ):
        self.endpoint_url = validate_endpoint_url(endpoint_url, allowed_hosts)
        self.secret = secret
        self.timeout = timeout
        self.auth_token = auth_token
        self.auth_header = auth_header
        self.auth_scheme = auth_scheme
        self._session_id = ""
        self._protocol = PROTOCOL_VERSIONS[0]

    def _headers(self, body: bytes, identity: dict[str, str], method: str = "POST", path: str = "/mcp") -> dict[str, str]:
        context = McpContext(
            tenant_id=identity.get("tenant_id", ""),
            user_id=identity.get("user_id", ""),
            agent_id=identity.get("agent_id", ""),
            approval_id=identity.get("approval_id", ""),
            timestamp=str(int(time.time())),
            nonce=str(uuid.uuid4()),
        )
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            **sign_headers(self.secret, context, method, path, body),
        }
        if self._session_id:
            headers["MCP-Session-Id"] = self._session_id
        if self.auth_token:
            credential = self.auth_token.strip()
            if self.auth_scheme and not credential.lower().startswith(self.auth_scheme.lower() + " "):
                # An enterprise MCP server expects the HTTP auth scheme, not a
                # bare token: ``Authorization: Bearer <token>``.
                credential = f"{self.auth_scheme} {credential}"
            headers[self.auth_header] = credential
        if identity.get("idempotency_key"):
            headers["Idempotency-Key"] = identity["idempotency_key"]
        return headers

    def _post(self, payload: dict[str, Any], identity: dict[str, str]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with httpx.Client(timeout=self.timeout, follow_redirects=False, trust_env=False) as client:
            response = client.post(self.endpoint_url, content=body, headers=self._headers(body, identity))
            session_id = response.headers.get("MCP-Session-Id")
            if session_id:
                self._session_id = session_id
            response.raise_for_status()
            raw = response.content[:MAX_RESPONSE_BYTES]
            if "application/json" in response.headers.get("content-type", ""):
                message = json.loads(raw.decode("utf-8"))
            else:
                events = [line[6:].strip() for line in raw.decode("utf-8").splitlines() if line.startswith("data:") and line[6:].strip()]
                if not events:
                    raise RemoteMcpError("remote MCP server returned no JSON-RPC result")
                message = json.loads(events[-1])
        if not isinstance(message, dict):
            raise RemoteMcpError("remote MCP server returned a non-object JSON-RPC response")
        if message.get("error"):
            error = message["error"]
            raise RemoteMcpError(error.get("message", "remote MCP call failed"), error.get("code"), error.get("data"))
        return message.get("result") or {}

    def request(self, method: str, params: dict[str, Any] | None = None, identity: dict[str, str] | None = None) -> dict[str, Any]:
        identity = identity or {}
        return self._post({"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method, "params": params or {}}, identity)

    def initialize(self, identity: dict[str, str] | None = None) -> dict[str, Any]:
        result = self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSIONS[0],
                "capabilities": {},
                "clientInfo": {"name": "ipx-tool-platform", "version": "1.0.0"},
            },
            identity,
        )
        self._protocol = result.get("protocolVersion", PROTOCOL_VERSIONS[0])
        return result

    def list_tools(self, identity: dict[str, str] | None = None) -> list[dict[str, Any]]:
        result = self.request("tools/list", {}, identity)
        tools = result.get("tools") or []
        return [tool for tool in tools if isinstance(tool, dict) and tool.get("name")]

    def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        identity: dict[str, str] | None = None,
        schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if schema:
            try:
                validate_arguments(schema, arguments)
            except ValueError as error:
                raise RemoteMcpError(str(error), -32602) from None
        from services.observability import span

        with span("ipx.mcp.tools_call", {"ipx.tool": tool_name, "ipx.endpoint": self.endpoint_url}) as current:
            result = self.request("tools/call", {"name": tool_name, "arguments": arguments}, identity)
            if current is not None:
                current.set_attribute("ipx.result_is_error", bool(result.get("isError")))
        if result.get("isError"):
            raise RemoteMcpError("remote MCP tool reported an execution error", ERR_TOOL_NOT_FOUND)
        return result


class HealthTracker:
    """Tracks endpoint health and opens a circuit after repeated failures."""

    def __init__(self, failure_threshold: int = 3, cooldown_seconds: float = 60.0, success_threshold: int = 1):
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.success_threshold = success_threshold
        self._states: dict[str, EndpointHealth] = {}

    def state(self, endpoint_url: str) -> EndpointHealth:
        if endpoint_url not in self._states:
            self._states[endpoint_url] = EndpointHealth(endpoint_url=endpoint_url)
        return self._states[endpoint_url]

    def is_circuit_open(self, endpoint_url: str) -> bool:
        state = self.state(endpoint_url)
        if state.circuit_open_until and time.time() < state.circuit_open_until:
            return True
        if state.circuit_open_until and time.time() >= state.circuit_open_until:
            # Cooldown elapsed: allow a probe through and reset the counter.
            state.circuit_open_until = 0.0
            state.consecutive_failures = 0
        return False

    def record_success(self, endpoint_url: str, protocol_version: str = "", tools: list[dict[str, Any]] | None = None) -> EndpointHealth:
        state = self.state(endpoint_url)
        state.status = "HEALTHY"
        state.last_checked_at = time.time()
        state.last_error = ""
        state.consecutive_failures = 0
        state.circuit_open_until = 0.0
        if protocol_version:
            state.protocol_version = protocol_version
        if tools is not None:
            state.discovered_tools = tools
        return state

    def record_failure(self, endpoint_url: str, error: str) -> EndpointHealth:
        state = self.state(endpoint_url)
        state.last_checked_at = time.time()
        state.last_error = error[:500]
        state.consecutive_failures += 1
        state.status = "UNHEALTHY"
        if state.consecutive_failures >= self.failure_threshold:
            state.circuit_open_until = time.time() + self.cooldown_seconds
            state.status = "CIRCUIT_OPEN"
        return state

    def snapshot(self) -> list[dict[str, Any]]:
        return [state.as_dict() for state in self._states.values()]

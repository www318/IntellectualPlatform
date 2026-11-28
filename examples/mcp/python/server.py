"""IPX MCP reference server — Python (standard library only).

Implements the IPX MCP Tool Protocol v1:
  * JSON-RPC 2.0 over Streamable HTTP (POST /mcp)
  * two authentication modes, selected with ``IPX_MCP_AUTH_MODE``
  * the shared ``crm_customer_lookup`` tool

Authentication modes
--------------------
``hmac`` (default)
    The signed identity context ``ipx-mcp-context-v1``. This is what the
    platform uses between its own services, and it binds the tenant, user,
    agent and approval to the request bytes.

``bearer``
    A plain ``Authorization: Bearer <token>`` header. This is what an
    enterprise tool server exposes to the outside world, because a tool server
    usually has no notion of IPX tenants.

Both modes are implemented side by side on purpose: the HMAC mode is the
platform internal contract and must not be weakened, the bearer mode is the
enterprise facing contract.

Run:
    IPX_INTERNAL_HMAC_SECRET=dev-secret IPX_MCP_PORT=8201 python3 server.py
    IPX_MCP_AUTH_MODE=bearer IPX_MCP_EXAMPLE_TOKEN=secret IPX_MCP_PORT=8201 python3 server.py
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

SIGNATURE_VERSION = "ipx-mcp-context-v1"
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
MAX_BODY_BYTES = 2 * 1024 * 1024
CLOCK_SKEW_SECONDS = 300
AUTH_MODES = ("hmac", "bearer")

ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603
ERR_UNAUTHORIZED = -32001
ERR_TOOL_NOT_FOUND = -32002

HEADER_VERSION = "x-ipx-signature-version"
HEADER_TENANT = "x-ipx-tenant-id"
HEADER_USER = "x-ipx-user-id"
HEADER_AGENT = "x-ipx-agent-id"
HEADER_APPROVAL = "x-ipx-approval-id"
HEADER_TIMESTAMP = "x-ipx-timestamp"
HEADER_NONCE = "x-ipx-nonce"
HEADER_SIGNATURE = "x-ipx-signature"

CUSTOMERS = {
    "C-10086": {"customer_id": "C-10086", "name": "张三", "level": "VIP"},
    "C-10087": {"customer_id": "C-10087", "name": "李四", "level": "NORMAL"},
}

TOOL_NAME = "crm_customer_lookup"
TOOL_SCHEMA = {
    "type": "object",
    "properties": {"customer_id": {"type": "string"}},
    "required": ["customer_id"],
    "additionalProperties": False,
}

# The second tool of the reference chain: it consumes the output of the first
# one, which is what the orchestrator dependency handling is verified against.
REPORT_TOOL_NAME = "crm_customer_report"
REPORT_TOOL_SCHEMA = {
    "type": "object",
    "properties": {"customer_id": {"type": "string"}, "level": {"type": "string"}},
    "required": ["customer_id", "level"],
    "additionalProperties": False,
}


class JsonRpcError(Exception):
    def __init__(self, code: int, message: str, data=None, http_status: int = 200):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data
        self.http_status = http_status


def auth_mode() -> str:
    return os.getenv("IPX_MCP_AUTH_MODE", "hmac").strip().lower()


def canonical_context(tenant_id, user_id, agent_id, approval_id, timestamp, nonce, method, path, body):
    body_hash = hashlib.sha256(body).hexdigest()
    return "\n".join((
        SIGNATURE_VERSION, tenant_id, user_id, agent_id, approval_id,
        timestamp, nonce, method.upper(), path, body_hash,
    ))


def sign(secret, tenant_id, user_id, agent_id, approval_id, timestamp, nonce, method, path, body):
    message = canonical_context(tenant_id, user_id, agent_id, approval_id, timestamp, nonce, method, path, body)
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def verify_hmac(secret, headers, method, path, body):
    """Validate the signed identity context. Returns the signed identity."""
    if headers.get(HEADER_VERSION, "") != SIGNATURE_VERSION:
        raise JsonRpcError(ERR_UNAUTHORIZED, f"unsupported signature version, expected {SIGNATURE_VERSION}")
    tenant_id = headers.get(HEADER_TENANT, "")
    user_id = headers.get(HEADER_USER, "")
    agent_id = headers.get(HEADER_AGENT, "")
    approval_id = headers.get(HEADER_APPROVAL, "")
    timestamp = headers.get(HEADER_TIMESTAMP, "")
    nonce = headers.get(HEADER_NONCE, "")
    signature = headers.get(HEADER_SIGNATURE, "")
    if not all(value.strip() for value in (tenant_id, user_id, agent_id, timestamp, nonce)):
        raise JsonRpcError(ERR_UNAUTHORIZED, "missing identity context")
    try:
        skew = abs(int(time.time()) - int(timestamp))
    except ValueError:
        raise JsonRpcError(ERR_UNAUTHORIZED, "invalid timestamp") from None
    if skew > CLOCK_SKEW_SECONDS:
        raise JsonRpcError(ERR_UNAUTHORIZED, "request timestamp outside the allowed window")
    expected = sign(secret, tenant_id, user_id, agent_id, approval_id, timestamp, nonce, method, path, body)
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise JsonRpcError(ERR_UNAUTHORIZED, "invalid internal signature")
    return {"tenant_id": tenant_id, "user_id": user_id, "agent_id": agent_id, "approval_id": approval_id}


def verify_bearer(headers):
    """Validate a plain bearer token, used by enterprise facing tool servers."""
    expected = os.getenv("IPX_MCP_EXAMPLE_TOKEN", "")
    if not expected:
        raise JsonRpcError(ERR_UNAUTHORIZED, "IPX_MCP_EXAMPLE_TOKEN is not configured")
    header = headers.get("authorization", "")
    prefix = "bearer "
    if not header.lower().startswith(prefix):
        raise JsonRpcError(ERR_UNAUTHORIZED, "missing bearer token")
    supplied = header[len(prefix):].strip()
    if not hmac.compare_digest(expected, supplied):
        raise JsonRpcError(ERR_UNAUTHORIZED, "invalid bearer token")
    return {"tenant_id": "", "user_id": "", "agent_id": "", "approval_id": ""}


def authenticate(headers, secret, method, path, body):
    mode = auth_mode()
    if mode == "bearer":
        return verify_bearer(headers)
    if mode == "hmac":
        return verify_hmac(secret, headers, method, path, body)
    raise JsonRpcError(ERR_UNAUTHORIZED, f"unsupported auth mode: {mode}")


def check_accept(headers):
    """The MCP transport requires the client to accept both content types."""
    accept = headers.get("accept", "").lower()
    if "application/json" not in accept or "text/event-stream" not in accept:
        raise JsonRpcError(
            ERR_INVALID_REQUEST,
            "Accept must include application/json and text/event-stream",
            http_status=406,
        )


def check_protocol_version(headers):
    """A protocol version the server does not implement must be refused."""
    version = headers.get("mcp-protocol-version", "").strip()
    if version and version not in PROTOCOL_VERSIONS:
        raise JsonRpcError(ERR_INVALID_PARAMS, f"unsupported MCP protocol version: {version}")


def validate_arguments(arguments):
    """Validate tool arguments against the tool JSON Schema."""
    if not isinstance(arguments, dict):
        raise JsonRpcError(ERR_INVALID_PARAMS, "arguments must be an object")
    schema = TOOL_SCHEMA
    properties = schema["properties"]
    for name in schema["required"]:
        if name not in arguments:
            raise JsonRpcError(ERR_INVALID_PARAMS, f"missing required argument: {name}")
    for name, value in arguments.items():
        if name not in properties:
            raise JsonRpcError(ERR_INVALID_PARAMS, f"unexpected argument: {name}")
        if properties[name]["type"] == "string" and not isinstance(value, str):
            raise JsonRpcError(ERR_INVALID_PARAMS, f"argument {name} must be a string")
    if not arguments["customer_id"].strip():
        raise JsonRpcError(ERR_INVALID_PARAMS, "customer_id must not be blank")


def build_report(arguments):
    if not isinstance(arguments, dict):
        raise JsonRpcError(ERR_INVALID_PARAMS, "arguments must be an object")
    for name in REPORT_TOOL_SCHEMA["required"]:
        if name not in arguments:
            raise JsonRpcError(ERR_INVALID_PARAMS, f"missing required argument: {name}")
    for name in arguments:
        if name not in REPORT_TOOL_SCHEMA["properties"]:
            raise JsonRpcError(ERR_INVALID_PARAMS, f"unexpected argument: {name}")
    level = arguments["level"].strip()
    if level not in {"VIP", "NORMAL", "UNKNOWN"}:
        raise JsonRpcError(ERR_INVALID_PARAMS, "level must be VIP, NORMAL or UNKNOWN")
    customer_id = arguments["customer_id"].strip()
    return {
        "customer_id": customer_id,
        "level": level,
        "report": f"客户 {customer_id} 等级 {level}，经营分析报告已生成",
    }


def lookup_customer(arguments):
    validate_arguments(arguments)
    customer_id = arguments["customer_id"].strip()
    record = CUSTOMERS.get(customer_id, {"customer_id": customer_id, "name": "未知客户", "level": "UNKNOWN"})
    return record


def handle_rpc(message, identity):
    if not isinstance(message, dict):
        raise JsonRpcError(ERR_INVALID_REQUEST, "request must be a JSON-RPC object")
    if message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        raise JsonRpcError(ERR_INVALID_REQUEST, "invalid JSON-RPC envelope")
    method = message["method"]
    params = message.get("params") or {}
    if not isinstance(params, dict):
        raise JsonRpcError(ERR_INVALID_PARAMS, "params must be an object")

    if method == "initialize":
        requested = params.get("protocolVersion", PROTOCOL_VERSIONS[0])
        if requested not in PROTOCOL_VERSIONS:
            raise JsonRpcError(ERR_INVALID_PARAMS, "unsupported MCP protocol version")
        return {
            "protocolVersion": requested,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "ipx-mcp-reference-python", "version": "1.0.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [
            {"name": TOOL_NAME, "description": "查询企业 CRM 客户信息", "inputSchema": TOOL_SCHEMA},
            {"name": REPORT_TOOL_NAME, "description": "根据客户等级生成经营分析报告", "inputSchema": REPORT_TOOL_SCHEMA},
        ]}
    if method == "tools/call":
        name = params.get("name")
        if name not in (TOOL_NAME, REPORT_TOOL_NAME):
            raise JsonRpcError(ERR_TOOL_NOT_FOUND, f"unknown tool: {name}")
        if name == REPORT_TOOL_NAME:
            record = build_report(params.get("arguments") or {})
            summary = record["report"]
            return {"content": [{"type": "text", "text": summary}], "structuredContent": record, "isError": False}
        record = lookup_customer(params.get("arguments") or {})
        summary = f"客户 {record['customer_id']} 姓名 {record['name']} 等级 {record['level']}"
        return {"content": [{"type": "text", "text": summary}], "structuredContent": record, "isError": False}
    raise JsonRpcError(ERR_METHOD_NOT_FOUND, f"unknown method: {method}")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ipx-mcp-reference-python/1.0"

    def log_message(self, fmt, *args):  # keep the reference output quiet
        if os.getenv("IPX_MCP_VERBOSE"):
            super().log_message(fmt, *args)

    def _send(self, status, payload=None):
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        if body:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _error(self, code, message, request_id=None, http_status=200):
        payload = {"jsonrpc": "2.0", "error": {"code": code, "message": message}}
        if request_id is not None:
            payload["id"] = request_id
        self._send(http_status, payload)

    def do_GET(self):
        if urlparse(self.path).path == "/health":
            self._send(200, {"status": "ok", "service": "ipx-mcp-reference-python",
                             "protocol": SIGNATURE_VERSION, "auth_mode": auth_mode(),
                             "timestamp": int(time.time())})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/mcp":
            self._send(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            self._send(413, {"error": "request too large"})
            return
        body = self.rfile.read(length) if length else b""
        headers = {key.lower(): value for key, value in self.headers.items()}
        secret = os.getenv("IPX_INTERNAL_HMAC_SECRET", "")
        try:
            check_accept(headers)
            check_protocol_version(headers)
            identity = authenticate(headers, secret, "POST", path, body)
        except JsonRpcError as error:
            self._error(error.code, error.message, http_status=error.http_status)
            return
        try:
            message = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._error(ERR_PARSE, "request body is not valid JSON")
            return
        if isinstance(message, dict) and message.get("method", "").startswith("notifications/"):
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        request_id = message.get("id") if isinstance(message, dict) else None
        try:
            result = handle_rpc(message, identity)
        except JsonRpcError as error:
            self._error(error.code, error.message, request_id, error.http_status)
            return
        except Exception as error:  # pragma: no cover - defensive
            self._error(ERR_INTERNAL, str(error)[:200], request_id)
            return
        self._send(200, {"jsonrpc": "2.0", "id": request_id, "result": result})


def main():
    port = int(os.getenv("IPX_MCP_PORT", "8201"))
    # Loopback by default; set IPX_MCP_HOST=0.0.0.0 to run it as a container.
    host = os.getenv("IPX_MCP_HOST", "127.0.0.1")
    server = ThreadingHTTPServer((host, port), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()

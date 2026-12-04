"""MCP Gateway: registry, health probing, circuit breaking and audited proxying.

The gateway is the only place that talks to remote MCP servers on behalf of
the Agent runtime. It owns four responsibilities:

* **registration** — an endpoint URL must be absolute, on an allowed host and
  must reference its credential through an environment variable, never a
  stored secret
* **health** — every endpoint is probed with ``initialize`` + ``tools/list``
  and its state is persisted, including the circuit breaker counter
* **dispatch** — arguments are validated against the registered tool JSON
  Schema *before* the call leaves the platform
* **audit** — every execution records the tool *version* and the endpoint it
  ran against, so a later schema change cannot hide what actually executed
"""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx

from services.agent_runtime.circuit_breaker import get_circuit_store
from services.agent_runtime.redaction import redact_json
from services.agent_runtime.remote_mcp import (
    CircuitOpenError,
    HealthTracker,
    RemoteMcpClient,
    RemoteMcpError,
    validate_arguments,
    validate_endpoint_url,
    validate_result,
)
from services.api.tool_sync import synchronize_server_tools

#: Number of consecutive probe failures before the circuit opens.
CIRCUIT_FAILURE_THRESHOLD = 3
#: How long the circuit stays open before a probe is allowed through again.
CIRCUIT_COOLDOWN_SECONDS = 60.0
#: Health probe interval.
HEALTH_PROBE_INTERVAL_SECONDS = 60.0

health_tracker = HealthTracker(
    failure_threshold=CIRCUIT_FAILURE_THRESHOLD,
    cooldown_seconds=CIRCUIT_COOLDOWN_SECONDS,
)


def _db_health_time(value: float):
    """Epoch seconds (heartbeat state) as the timestamptz the column stores."""
    return datetime.fromtimestamp(value, UTC) if value else None


class GatewayError(RuntimeError):
    """A gateway level failure that the API should surface as a 4xx."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def allowed_hosts() -> list[str]:
    """Hosts a remote MCP endpoint may live on."""
    raw = os.getenv("IPX_TOOLS_ALLOWED_HOSTS", "") or os.getenv("IPX_MCP_ALLOWED_HOSTS", "")
    return [item.strip() for item in raw.split(",") if item.strip()]


def _require_allowed_hosts() -> list[str]:
    """Fail closed when no allowlist is configured.

    Registration used to accept any host when the environment variable was
    empty, which made the "endpoint must be allowlisted" rule optional.
    """
    hosts = allowed_hosts()
    if not hosts:
        raise GatewayError(
            "MCP endpoint host allowlist is not configured; set IPX_TOOLS_ALLOWED_HOSTS", 503
        )
    return hosts


def resolve_secret(auth_env: str) -> str:
    """Resolve a credential reference; secrets are never stored in the database.

    统一走 ``services.api.secrets.secret``：先读 ``<NAME>_FILE``（Docker/K8s/systemd
    注入惯例），再读环境变量，保证 dispatch 与 discover 两条链路解析规则一致。
    """
    if not auth_env:
        return ""
    if not auth_env.replace("_", "").isalnum():
        raise GatewayError("Credential reference must be an environment variable name")
    from services.api.secrets import secret as env_secret

    value = env_secret(auth_env, "")
    if not value:
        raise GatewayError(f"Credential environment variable {auth_env} is not set")
    return value


def register_endpoint(
    db,
    tenant_id: str,
    name: str,
    endpoint_url: str,
    auth_env: str = "",
    protocol_version: str = "",
) -> dict[str, Any]:
    """Register a remote MCP endpoint after validating it."""
    try:
        validate_endpoint_url(endpoint_url, _require_allowed_hosts())
    except GatewayError:
        raise
    except ValueError as error:
        raise GatewayError(str(error)) from error
    resolve_secret(auth_env)
    existing = db.execute("SELECT id FROM mcp_servers WHERE tenant_id=? AND name=?", (tenant_id, name)).fetchone()
    if existing:
        raise GatewayError("An MCP endpoint with this name already exists", 409)
    server_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO mcp_servers(id,tenant_id,name,endpoint_url,auth_env,protocol_version,status) "
        "VALUES(?,?,?,?,?,?,'draft')",
        (server_id, tenant_id, name, endpoint_url, auth_env, protocol_version),
    )
    return {"id": server_id, "name": name, "endpoint_url": endpoint_url}


def endpoint_row(db, tenant_id: str, endpoint_id: str):
    row = db.execute("SELECT * FROM mcp_servers WHERE id=? AND tenant_id=?", (endpoint_id, tenant_id)).fetchone()
    if not row:
        raise GatewayError("MCP endpoint not found", 404)
    return row


def probe_endpoint(db, tenant_id: str, endpoint_id: str, secret: str) -> dict[str, Any]:
    """Run a health probe and persist the outcome, including circuit state."""
    hosts = _require_allowed_hosts()
    server = endpoint_row(db, tenant_id, endpoint_id)
    endpoint_url = server["endpoint_url"]
    try:
        client = RemoteMcpClient(
            endpoint_url,
            secret,
            allowed_hosts=hosts,
            timeout=15.0,
            auth_token=resolve_secret(server["auth_env"]),
        )
        init = client.initialize({"tenant_id": tenant_id, "user_id": "health-probe", "agent_id": "health-probe"})
        tools = client.list_tools({"tenant_id": tenant_id, "user_id": "health-probe", "agent_id": "health-probe"})
        state = health_tracker.record_success(endpoint_url, init.get("protocolVersion", ""), tools)
        get_circuit_store().record(state)
    except (RemoteMcpError, httpx.HTTPError, ValueError, GatewayError) as error:
        state = health_tracker.record_failure(endpoint_url, str(error))
        get_circuit_store().record(state)
        db.execute(
            "UPDATE mcp_servers SET status='error',endpoint_health_status=?,endpoint_last_checked_at=?,endpoint_last_error=?,"
            "endpoint_consecutive_failures=?,endpoint_circuit_open_until=? WHERE id=? AND tenant_id=?",
            (state.status, _db_health_time(state.last_checked_at), state.last_error, state.consecutive_failures,
             _db_health_time(state.circuit_open_until), endpoint_id, tenant_id),
        )
        db.commit()
        return {**state.as_dict(), "endpoint_id": endpoint_id, "healthy": False}

    circuit_reset = None
    db.execute(
        "UPDATE mcp_servers SET status='ready',endpoint_health_status=?,endpoint_last_checked_at=?,endpoint_last_error='',"
        "endpoint_consecutive_failures=0,endpoint_circuit_open_until=?,endpoint_discovered_tools=?,"
        "protocol_version=? WHERE id=? AND tenant_id=?",
        (state.status, _db_health_time(state.last_checked_at), circuit_reset, json.dumps(state.discovered_tools, ensure_ascii=False),
         state.protocol_version or server["protocol_version"], endpoint_id, tenant_id),
    )
    db.commit()
    return {**state.as_dict(), "endpoint_id": endpoint_id, "healthy": True}


def sync_endpoint_tools(db, tenant_id: str, endpoint_id: str, secret: str) -> dict[str, Any]:
    """Discover the remote tools and register them as tenant tool definitions."""
    hosts = _require_allowed_hosts()
    server = endpoint_row(db, tenant_id, endpoint_id)
    try:
        client = RemoteMcpClient(
            server["endpoint_url"],
            secret,
            allowed_hosts=hosts,
            timeout=15.0,
            auth_token=resolve_secret(server["auth_env"]),
        )
        identity = {"tenant_id": tenant_id, "user_id": "tool-sync", "agent_id": "tool-sync"}
        init = client.initialize(identity)
        tools = client.list_tools(identity)
    except (RemoteMcpError, httpx.HTTPError, ValueError, GatewayError) as error:
        raise GatewayError(f"Could not reach the MCP endpoint: {error}", 502) from error
    summary = synchronize_server_tools(db, tenant_id, server, tools)
    db.execute(
        "UPDATE mcp_servers SET protocol_version=?,status='ready',endpoint_health_status='HEALTHY',"
        "endpoint_last_checked_at=?,endpoint_discovered_tools=? WHERE id=? AND tenant_id=?",
        (init.get("protocolVersion", server["protocol_version"]), _db_health_time(time.time()),
         json.dumps(tools, ensure_ascii=False), endpoint_id, tenant_id),
    )
    db.commit()
    return {"protocol_version": init.get("protocolVersion", ""), "tools": [item["name"] for item in tools], **summary}


def _validate_for_dispatch(tool_row, arguments: dict[str, Any], hosts: list[str]) -> tuple[str, dict[str, Any]]:
    """Validate the arguments and the circuit state before anything leaves IPX."""
    try:
        validate_endpoint_url(tool_row["endpoint_url"], hosts)
    except ValueError as error:
        raise GatewayError(str(error), 400) from error
    schema = json.loads(tool_row["input_schema_json"])
    try:
        validate_arguments(schema, arguments)
    except ValueError as error:
        raise GatewayError(str(error), 422) from error
    endpoint_url = tool_row["endpoint_url"]
    if health_tracker.is_circuit_open(endpoint_url):
        raise GatewayError(f"The MCP endpoint {endpoint_url} is in an open circuit", 503)
    # Another replica may have opened the circuit for this endpoint.
    shared_open_for = get_circuit_store().is_open(endpoint_url)
    if shared_open_for:
        raise GatewayError(
            f"The MCP endpoint {endpoint_url} is in an open circuit for {int(shared_open_for)}s more", 503
        )
    return endpoint_url, schema


def _dispatch_timeout(tool_row) -> float:
    """工具级 ``timeout_ms`` 生效（G6）：钳制 1-300 秒，缺省 20 秒。"""
    try:
        seconds = int(tool_row["timeout_ms"] or 0) / 1000.0
    except (TypeError, ValueError, KeyError):
        seconds = 0.0
    if seconds <= 0:
        return 20.0
    return min(max(seconds, 1.0), 300.0)


def _call_and_audit(
    db,
    tool_row,
    arguments: dict[str, Any],
    identity: dict[str, str],
    secret: str,
    execution_id: str,
    endpoint_url: str,
    schema: dict[str, Any],
    hosts: list[str],
) -> dict[str, Any]:
    """Perform one remote call and write the outcome into the execution row.

    The row is owned by the caller: it may have been created when the call
    needed an approval, so this function only fills it in.
    """
    started = time.monotonic()
    try:
        client = RemoteMcpClient(
            endpoint_url,
            secret,
            allowed_hosts=hosts,
            timeout=_dispatch_timeout(tool_row),
            auth_token=resolve_secret(tool_row["auth_env"]),
        )
        result = client.call_tool(tool_row["remote_name"], arguments, identity, schema)
        output_schema_raw = tool_row["output_schema_json"] if "output_schema_json" in tool_row.keys() else None
        if output_schema_raw:
            try:
                validate_result(json.loads(output_schema_raw), result)
            except (ValueError, TypeError) as error:
                raise RemoteMcpError(f"tool result violated its output_schema: {error}", -32603) from error
    except CircuitOpenError as error:
        get_circuit_store().record(health_tracker.record_failure(endpoint_url, str(error)))
        db.execute(
            "UPDATE tool_executions SET status='failed',error=?,duration_ms=?,tool_version=?,endpoint_url=?,"
            "completed_at=CURRENT_TIMESTAMP WHERE id=?",
            (str(error)[:1000], int((time.monotonic() - started) * 1000), tool_row["version"], endpoint_url,
             execution_id),
        )
        db.commit()
        raise GatewayError(str(error), 503) from error
    except (RemoteMcpError, httpx.HTTPError, ValueError) as error:
        get_circuit_store().record(health_tracker.record_failure(endpoint_url, str(error)))
        db.execute(
            "UPDATE tool_executions SET status='failed',error=?,duration_ms=?,tool_version=?,endpoint_url=?,"
            "completed_at=CURRENT_TIMESTAMP WHERE id=?",
            (str(error)[:1000], int((time.monotonic() - started) * 1000), tool_row["version"], endpoint_url,
             execution_id),
        )
        db.commit()
        raise GatewayError(str(error), 502) from error

    elapsed = int((time.monotonic() - started) * 1000)
    get_circuit_store().record(health_tracker.record_success(endpoint_url))
    db.execute(
        "UPDATE tool_executions SET status='completed',result_json=?,duration_ms=?,tool_version=?,endpoint_url=?,"
        "completed_at=CURRENT_TIMESTAMP WHERE id=?",
        (json.dumps(redact_json(result), ensure_ascii=False, default=str), elapsed, tool_row["version"], endpoint_url,
         execution_id),
    )
    db.commit()
    return {"execution_id": execution_id, "tool": tool_row["name"], "tool_version": tool_row["version"], "result": result}


def dispatch_remote_tool(
    db,
    tenant_id: str,
    tool_row,
    arguments: dict[str, Any],
    identity: dict[str, str],
    secret: str,
    execution_id: str,
) -> dict[str, Any]:
    """Dispatch a remote call into an execution row that already exists.

    Approval decisions reach this path: the row was created when the call was
    queued, so validation, the circuit breaker and the audit must all still run
    here instead of calling the remote server directly.
    """
    hosts = _require_allowed_hosts()
    endpoint_url, schema = _validate_for_dispatch(tool_row, arguments, hosts)
    return _call_and_audit(
        db, tool_row, arguments, identity, secret, execution_id, endpoint_url, schema, hosts
    )


def call_remote_tool(
    db,
    tenant_id: str,
    tool_id: str,
    arguments: dict[str, Any],
    identity: dict[str, str],
    secret: str,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Validate, dispatch and audit one remote tool call.

    The execution row records the tool version that actually ran, not the
    version that happened to be current when the audit is read later.
    """
    tool = db.execute(
        "SELECT t.*,s.endpoint_url,s.auth_env,s.protocol_version FROM tool_definitions t "
        "JOIN mcp_servers s ON s.id=t.server_id WHERE t.id=? AND t.tenant_id=? AND t.enabled=TRUE",
        (tool_id, tenant_id),
    ).fetchone()
    if not tool:
        raise GatewayError("Tool is not available to this tenant", 404)

    # Validate before creating an execution row: a rejected call must not look
    # like it ran.
    hosts = _require_allowed_hosts()
    endpoint_url, schema = _validate_for_dispatch(tool, arguments, hosts)

    execution_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO tool_executions(id,tenant_id,agent_id,run_id,tool_id,requested_by,tool_name,status,"
        "tool_version,endpoint_url,arguments_json) VALUES(?,?,?,?,?,?,?,'running',?,?,?)",
        (execution_id, tenant_id, identity.get("agent_id") or None, run_id, tool_id,
         identity.get("user_id") or None, tool["name"], tool["version"], endpoint_url,
         json.dumps(redact_json(arguments), ensure_ascii=False)),
    )
    db.commit()
    return _call_and_audit(
        db, tool, arguments, identity, secret, execution_id, endpoint_url, schema, hosts
    )


def bind_tool_to_agent(db, tenant_id: str, agent_id: str, tool_id: str, enabled: bool = True,
                       requires_approval: bool = False) -> dict[str, Any]:
    """Bind or unbind a tool for an Agent, keeping the binding tenant scoped."""
    agent = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?", (agent_id, tenant_id)).fetchone()
    if not agent:
        raise GatewayError("Agent not found", 404)
    tool = db.execute("SELECT id FROM tool_definitions WHERE id=? AND tenant_id=?", (tool_id, tenant_id)).fetchone()
    if not tool:
        raise GatewayError("Tool not found", 404)
    db.execute(
        "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(agent_id,tool_id) DO UPDATE SET enabled=excluded.enabled,requires_approval=excluded.requires_approval",
        (str(uuid.uuid4()), tenant_id, agent_id, tool_id, enabled, requires_approval),
    )
    db.commit()
    return {"agent_id": agent_id, "tool_id": tool_id, "enabled": enabled, "requires_approval": requires_approval}


def discover_for_agent(db, tenant_id: str, agent_id: str, secret: str) -> dict[str, Any]:
    """Auto discovery: read the tool list of every endpoint the Agent uses.

    The Agent does not need a curated tool list. Whatever the bound endpoints
    publish becomes available, and the schema is synchronised into the tenant
    catalogue together with the version history.
    """
    rows = db.execute(
        "SELECT DISTINCT s.id,s.name,s.endpoint_url FROM mcp_servers s "
        "JOIN tool_definitions t ON t.server_id=s.id AND t.tenant_id=s.tenant_id "
        "JOIN agent_tool_bindings b ON b.tool_id=t.id AND b.tenant_id=t.tenant_id "
        "WHERE b.agent_id=? AND s.tenant_id=? ORDER BY s.name",
        (agent_id, tenant_id),
    ).fetchall()
    discovered: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for row in rows:
        try:
            summary = sync_endpoint_tools(db, tenant_id, row["id"], secret)
            discovered.append({"endpoint": row["name"], "tools": summary["tools"], **{
                key: value for key, value in summary.items() if key in {"created", "versioned", "disabled"}
            }})
        except GatewayError as error:
            failures.append({"endpoint": row["name"], "error": str(error)})
    return {
        "agent_id": agent_id,
        "endpoints": discovered,
        "failures": failures,
        "tool_count": sum(len(item["tools"]) for item in discovered),
    }


def list_endpoint_health(db, tenant_id: str) -> list[dict[str, Any]]:
    """Endpoint inventory including the persisted health and circuit state."""
    rows = db.execute(
        "SELECT id,name,endpoint_url,auth_env,protocol_version,status,endpoint_health_status,"
        "endpoint_last_checked_at,endpoint_last_error,endpoint_consecutive_failures,endpoint_circuit_open_until,"
        "endpoint_discovered_tools,(SELECT COUNT(*) FROM tool_definitions t WHERE t.server_id=mcp_servers.id AND t.enabled=TRUE) "
        "AS tool_count FROM mcp_servers WHERE tenant_id=? ORDER BY created_at DESC",
        (tenant_id,),
    ).fetchall()
    now = datetime.now(UTC)
    inventory = []
    for row in rows:
        item = dict(row)
        item["credential_configured"] = bool(item.pop("auth_env", ""))
        opened_until = item["endpoint_circuit_open_until"]
        if isinstance(opened_until, datetime) and opened_until.tzinfo is None:
            opened_until = opened_until.replace(tzinfo=UTC)
        item["circuit_open"] = bool(opened_until and opened_until > now)
        try:
            item["discovered_tools"] = json.loads(item["endpoint_discovered_tools"] or "[]")
        except json.JSONDecodeError:
            item["discovered_tools"] = []
        item.pop("endpoint_discovered_tools", None)
        inventory.append(item)
    return inventory

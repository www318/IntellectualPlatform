"""MCP server registry, remote endpoint gateway and the JSON-RPC endpoint."""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from services.agent_runtime.approval_gate import needs_approval, snapshot_digest
from services.agent_runtime.core import ToolRegistry
from services.agent_runtime.device_tools import call_device_tool
from services.agent_runtime.mcp_client import discover_tools, validate_server_url
from services.agent_runtime.mcp_gateway import (
    GatewayError,
    dispatch_remote_tool,
    list_endpoint_health,
    probe_endpoint,
    register_endpoint,
    sync_endpoint_tools,
)
from services.api.mcp_manifest import ManifestError, apply_manifest_policy, validate_manifest
from services.api.database import get_db
from services.api.routers.common import audit, knowledge_answer, owned_kb, require_admin
from services.api.routers.models import McpEndpointCreateRequest, McpServerCreateRequest
from services.api.security import current_user
from services.api.tool_sync import synchronize_server_tools
from services.agent_runtime.redaction import redact_json
from services.api.secrets import secret

router = APIRouter()


# --- response models -------------------------------------------------------
# Endpoints that return plain dicts get an empty schema by default. The models
# below describe exactly what each handler (and the gateway helpers it calls)
# returns; ``extra="allow"`` + ``response_model_exclude_unset`` keeps the JSON
# wire format unchanged. ``POST /api/mcp`` and ``GET /api/mcp`` are intentionally
# left unmodelled: they return JSONResponse/Response instances, including
# JSON-RPC error responses and 202/405 empty responses.


class McpManifestPolicy(BaseModel):
    """Result of ``apply_manifest_policy`` (also embedded in sync summaries)."""

    model_config = ConfigDict(extra="allow")

    allow: list[str]
    approvalRequired: list[str]
    readOnly: bool
    enabled: int
    disabled: int
    riskUpdated: int


class McpServerSummary(BaseModel):
    """One row from ``GET /api/mcp/servers``."""

    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    endpoint_url: str
    protocol_version: str
    status: str
    created_at: Any = None
    credential_configured: int
    tool_count: int


class McpServerRegistered(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    protocol_version: str
    tools: list[str]


class McpServerSyncResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    protocol_version: str
    tools: list[str]
    created: int
    versioned: int
    disabled: int
    policy: McpManifestPolicy | None = None


class McpEndpointHealth(BaseModel):
    """One endpoint inventory entry from ``list_endpoint_health``."""

    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    endpoint_url: str
    protocol_version: str
    status: str
    endpoint_health_status: str
    endpoint_last_checked_at: Any = None
    endpoint_last_error: str
    endpoint_consecutive_failures: int
    endpoint_circuit_open_until: Any = None
    tool_count: int
    credential_configured: bool
    circuit_open: bool
    discovered_tools: list[dict[str, Any]]


class McpEndpointRegistered(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    endpoint_url: str


class McpEndpointProbeResult(BaseModel):
    """``probe_endpoint`` result (``EndpointHealth.as_dict`` plus two keys)."""

    model_config = ConfigDict(extra="allow")

    endpoint_url: str
    status: str
    last_checked_at: float
    last_error: str
    consecutive_failures: int
    circuit_open_until: float
    protocol_version: str
    discovered_tools: list[dict[str, Any]]
    endpoint_id: str
    healthy: bool


class McpEndpointSyncResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    protocol_version: str
    tools: list[str]
    created: int
    versioned: int
    disabled: int
    policy: McpManifestPolicy | None = None


class McpManifestInstallResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    server_id: str
    name: str
    endpoint_url: str
    protocol_version: str
    created: bool
    tools: list[str]
    policy: McpManifestPolicy


MCP_PROTOCOL_VERSIONS = {"2025-11-25", "2025-06-18", "2025-03-26"}


@router.get("/api/mcp/servers", response_model=list[McpServerSummary], response_model_exclude_unset=True)
def list_mcp_servers(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute("SELECT s.id,s.name,s.endpoint_url,s.protocol_version,s.status,s.created_at,CASE WHEN s.auth_env='' THEN 0 ELSE 1 END AS credential_configured,(SELECT COUNT(*) FROM tool_definitions t WHERE t.server_id=s.id) AS tool_count FROM mcp_servers s WHERE s.tenant_id=? ORDER BY s.created_at DESC", (auth["tenant"],)).fetchall()
    return [dict(row) for row in rows]


@router.post(
    "/api/mcp/servers", status_code=201,
    response_model=McpServerRegistered, response_model_exclude_unset=True,
)
async def register_mcp_server(body: McpServerCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    name = re.sub(r"[^a-z0-9_-]+", "-", body.name.lower()).strip("-_")
    if not name:
        raise HTTPException(422, "Server name must contain letters or digits")
    try:
        validate_server_url(body.endpoint_url)
        protocol, tools = await discover_tools(body.endpoint_url, body.auth_env)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(400, str(error)) from error
    except Exception as error:
        raise HTTPException(502, "Could not initialize or discover tools from the MCP server") from error
    server_id = str(uuid.uuid4())

    def _register() -> list[str]:
        """写库段：登记 server 与发现的工具（一次线程切换跑完整段）。"""
        try:
            db.execute("INSERT INTO mcp_servers(id,tenant_id,name,endpoint_url,auth_env,protocol_version) VALUES(?,?,?,?,?,?)", (server_id, auth["tenant"], name, body.endpoint_url, body.auth_env, protocol))
            registered = []
            for item in tools:
                remote_name = item["name"]
                local_name = f"{name}__{remote_name}"
                schema = item["inputSchema"]
                db.execute("INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,server_id,remote_name) VALUES(?,?,?,?,? ,?,'mcp',?,?)", (str(uuid.uuid4()), auth["tenant"], local_name, "1.0.0", item.get("description", "")[:1000], json.dumps(schema, ensure_ascii=False), server_id, remote_name))
                registered.append(local_name)
            audit(db, auth, "mcp.server.register", "mcp_server", server_id, {"name": name, "discovered_tool_count": len(registered)})
            db.commit()
        except Exception as error:
            db.rollback()
            raise HTTPException(409, "Could not register MCP server; the name or tool versions may already exist") from error
        return registered

    registered = await run_in_threadpool(_register)
    return {"id": server_id, "name": name, "protocol_version": protocol, "tools": registered}


@router.post(
    "/api/mcp/servers/{server_id}/sync",
    response_model=McpServerSyncResult, response_model_exclude_unset=True,
)
async def sync_mcp_server(server_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)

    def _load():
        return db.execute("SELECT * FROM mcp_servers WHERE id=? AND tenant_id=?", (server_id, auth["tenant"])).fetchone()

    server = await run_in_threadpool(_load)
    if not server:
        raise HTTPException(404, "MCP server not found")

    def _sync() -> dict:
        summary = synchronize_server_tools(db, auth["tenant"], server, tools)
        db.execute("UPDATE mcp_servers SET protocol_version=?,status='ready' WHERE id=?", (protocol, server_id))
        audit(db, auth, "mcp.server.sync", "mcp_server", server_id, {"tool_count": len(tools), **summary})
        db.commit()
        return summary

    try:
        validate_server_url(server["endpoint_url"])
        protocol, tools = await discover_tools(server["endpoint_url"], server["auth_env"])
        summary = await run_in_threadpool(_sync)
    except Exception as error:
        await run_in_threadpool(db.rollback)
        raise HTTPException(502, "Could not synchronize tools from the MCP server") from error
    return {"id": server_id, "protocol_version": protocol, "tools": [item["name"] for item in tools], **summary}


def _internal_secret() -> str:
    hmac_secret = secret("IPX_INTERNAL_HMAC_SECRET")
    if not hmac_secret:
        raise HTTPException(503, "IPX_INTERNAL_HMAC_SECRET is not configured")
    return hmac_secret


@router.get(
    "/api/mcp/endpoints",
    response_model=list[McpEndpointHealth], response_model_exclude_unset=True,
)
def list_mcp_endpoints(auth=Depends(current_user), db=Depends(get_db)):
    """Endpoint inventory with health status, failure count and circuit state."""
    require_admin(db, auth)
    return list_endpoint_health(db, auth["tenant"])


@router.post(
    "/api/mcp/endpoints", status_code=201,
    response_model=McpEndpointRegistered, response_model_exclude_unset=True,
)
def register_mcp_endpoint(body: McpEndpointCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    """Register a remote MCP endpoint; the credential is referenced, never stored."""
    require_admin(db, auth)
    name = re.sub(r"[^a-z0-9_-]+", "-", body.name.lower()).strip("-_")
    if not name:
        raise HTTPException(422, "Endpoint name must contain letters or digits")
    try:
        registered = register_endpoint(
            db, auth["tenant"], name, body.endpointUrl, body.authSecretRef, body.protocolVersion
        )
    except GatewayError as error:
        raise HTTPException(error.status_code, str(error)) from error
    audit(db, auth, "mcp.endpoint.register", "mcp_endpoint", registered["id"],
          {"name": name, "endpoint_url": body.endpointUrl, "auth_secret_ref": body.authSecretRef})
    db.commit()
    return registered


@router.post(
    "/api/mcp/endpoints/{endpoint_id}/probe",
    response_model=McpEndpointProbeResult, response_model_exclude_unset=True,
)
def probe_mcp_endpoint(endpoint_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Run one health probe and persist the endpoint health and circuit state."""
    require_admin(db, auth)
    result = probe_endpoint(db, auth["tenant"], endpoint_id, _internal_secret())
    audit(db, auth, "mcp.endpoint.probe", "mcp_endpoint", endpoint_id,
          {"status": result["status"], "consecutive_failures": result["consecutive_failures"]})
    db.commit()
    return result


@router.post(
    "/api/mcp/endpoints/{endpoint_id}/sync",
    response_model=McpEndpointSyncResult, response_model_exclude_unset=True,
)
def sync_mcp_endpoint(endpoint_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Discover the remote tools and register them as tenant tool definitions."""
    require_admin(db, auth)
    try:
        result = sync_endpoint_tools(db, auth["tenant"], endpoint_id, _internal_secret())
    except GatewayError as error:
        raise HTTPException(error.status_code, str(error)) from error
    audit(db, auth, "mcp.endpoint.sync", "mcp_endpoint", endpoint_id, {"tool_count": len(result["tools"])})
    db.commit()
    return result


@router.post(
    "/api/mcp/manifests",
    response_model=McpManifestInstallResult, response_model_exclude_unset=True,
)
def install_mcp_manifest(body: dict, auth=Depends(current_user), db=Depends(get_db)):
    """Install or re-apply a declarative ``MCPServer`` manifest.

    Validation, registration, probing and discovery all reuse the existing
    gateway, so installing never writes a parallel configuration model. A
    repeated manifest is idempotent; a manifest that changes the endpoint under
    an existing name is a conflict rather than a silent takeover.
    """
    require_admin(db, auth)
    try:
        manifest = validate_manifest(body)
    except ManifestError as error:
        raise HTTPException(error.status_code, str(error)) from error

    existing = db.execute(
        "SELECT id,endpoint_url FROM mcp_servers WHERE tenant_id=? AND name=?",
        (auth["tenant"], manifest["name"]),
    ).fetchone()
    created = existing is None
    if existing:
        if existing["endpoint_url"] != manifest["endpoint_url"]:
            raise HTTPException(409, "A different endpoint is already registered under this name")
        server_id = existing["id"]
    else:
        try:
            server_id = register_endpoint(
                db, auth["tenant"], manifest["name"], manifest["endpoint_url"], manifest["auth_env"]
            )["id"]
        except GatewayError as error:
            raise HTTPException(error.status_code, str(error)) from error

    try:
        probe = probe_endpoint(db, auth["tenant"], server_id, _internal_secret())
        if not probe["healthy"]:
            raise GatewayError(
                f"MCP endpoint probe failed: {probe.get('last_error') or 'unreachable'}", 502
            )
        synced = sync_endpoint_tools(db, auth["tenant"], server_id, _internal_secret())
    except GatewayError as error:
        if created:
            db.execute("DELETE FROM mcp_servers WHERE id=? AND tenant_id=?", (server_id, auth["tenant"]))
            db.commit()
        raise HTTPException(error.status_code, str(error)) from error

    policy = apply_manifest_policy(db, auth["tenant"], server_id, manifest)
    # 保存 manifest 策略，供每次 /sync 后重新收敛 allow 白名单（G12）。
    db.execute(
        "UPDATE mcp_servers SET manifest_policy_json=? WHERE id=? AND tenant_id=?",
        (json.dumps(manifest, ensure_ascii=False, sort_keys=True), server_id, auth["tenant"]),
    )
    audit(db, auth, "mcp.manifest.install", "mcp_server", server_id,
          {"name": manifest["name"], "tools": len(synced["tools"]), **policy})
    db.commit()
    return {
        "server_id": server_id,
        "name": manifest["name"],
        "endpoint_url": manifest["endpoint_url"],
        "protocol_version": probe.get("protocol_version", ""),
        "created": created,
        "tools": synced["tools"],
        "policy": policy,
    }


@router.post("/api/mcp")
async def mcp_endpoint(request: Request, auth=Depends(current_user), db=Depends(get_db)):
    origin = request.headers.get("origin")
    allowed_origins = {origin.strip() for origin in os.getenv("IPX_MCP_ALLOWED_ORIGINS", "http://localhost:8000").split(",") if origin.strip()}
    if origin and origin not in allowed_origins:
        raise HTTPException(403, "MCP Origin is not allowed")
    accepted = {value.strip().split(";", 1)[0].lower() for value in request.headers.get("accept", "").split(",") if value.strip()}
    if not {"application/json", "text/event-stream"}.issubset(accepted):
        raise HTTPException(406, "MCP clients must accept application/json and text/event-stream")
    protocol = request.headers.get("mcp-protocol-version", "2025-03-26")
    if protocol not in MCP_PROTOCOL_VERSIONS:
        raise HTTPException(400, "Unsupported MCP protocol version")
    message = await request.json()
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return JSONResponse({"jsonrpc": "2.0", "id": message.get("id") if isinstance(message, dict) else None,
                             "error": {"code": -32600, "message": "Invalid JSON-RPC request"}})
    method, request_id = message["method"], message.get("id")
    if method.startswith("notifications/") and request_id is None:
        return Response(status_code=202)
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "params must be an object"}})

    def _list_tools() -> dict:
        """tools/list 的同步 DB 段。"""
        agent_id = params.get("agent_id")
        if agent_id:
            agent = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'", (agent_id, auth["tenant"])).fetchone()
        else:
            agent = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant' AND status='active'", (auth["tenant"],)).fetchone()
        if not agent:
            return {"tools": []}
        bindings = db.execute("SELECT t.name,t.description,t.input_schema_json,t.risk_level,b.requires_approval FROM agent_tool_bindings b JOIN tool_definitions t ON t.id=b.tool_id WHERE b.agent_id=? AND b.tenant_id=? AND b.enabled=TRUE AND t.enabled=TRUE ORDER BY t.name", (agent["id"], auth["tenant"])).fetchall()
        return {"tools": [{"name": row["name"], "description": row["description"], "inputSchema": json.loads(row["input_schema_json"]), "annotations": {"readOnlyHint": not needs_approval(row["risk_level"], bool(row["requires_approval"])), "destructiveHint": needs_approval(row["risk_level"], bool(row["requires_approval"]))}} for row in bindings]}

    def _call_tool() -> tuple:
        """tools/call 的同步段：DB 读写与同步 HTTP（远程 MCP、设备通道）。

        返回 ``(response, result, pending)``，三者恰有一个非空：直接回包的
        JSONResponse、最终 result，或要先启动 Temporal 审批流的待续状态。
        """
        agent_id = params.get("agent_id")
        if agent_id:
            agent = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'", (agent_id, auth["tenant"])).fetchone()
        else:
            agent = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant' AND status='active'", (auth["tenant"],)).fetchone()
        tool_row = None
        if agent:
            tool_row = db.execute("SELECT t.*,b.requires_approval,s.endpoint_url,s.auth_env,s.protocol_version FROM agent_tool_bindings b JOIN tool_definitions t ON t.id=b.tool_id LEFT JOIN mcp_servers s ON s.id=t.server_id WHERE b.agent_id=? AND b.tenant_id=? AND b.enabled=TRUE AND t.name=? AND t.enabled=TRUE", (agent["id"], auth["tenant"], tool_name)).fetchone()
        if not tool_row:
            return None, {"content": [{"type": "text", "text": "Tool is not available to this Agent"}], "isError": True}, None
        registry = ToolRegistry()
        registry.register(tool_name, tool_row["description"], lambda **_: None, json.loads(tool_row["input_schema_json"]))
        try:
            registry.invoke(tool_name, arguments)
        except (ValueError, KeyError) as error:
            return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": str(error)}}), None, None
        execution_id = str(uuid.uuid4())
        approval_required = needs_approval(tool_row["risk_level"], bool(tool_row["requires_approval"]))
        db.execute(
            "INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,tool_name,status,arguments_json,endpoint_url) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (execution_id, auth["tenant"], agent["id"], tool_row["id"], auth["sub"], tool_name,
             "waiting_approval" if approval_required else "running", json.dumps(redact_json(arguments), ensure_ascii=False),
             tool_row["endpoint_url"] or ""),
        )
        if approval_required:
            approver_user_id = params.get("approver_user_id")
            approver = db.execute(
                "SELECT 1 FROM users u JOIN user_roles ur ON ur.user_id=u.id JOIN roles r ON r.id=ur.role_id "
                "WHERE u.id=? AND u.tenant_id=? AND r.tenant_id=? AND r.name='admin'",
                (approver_user_id, auth["tenant"], auth["tenant"]),
            ).fetchone()
            if not approver or approver_user_id == auth["sub"]:
                db.rollback()
                return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "A different tenant administrator must be selected as approver"}}), None, None
            approval_id = str(uuid.uuid4())
            expires_at = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
            digest = snapshot_digest(auth["tenant"], auth["sub"], agent["id"], tool_row["id"], tool_name, arguments)
            db.execute("INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,approver_user_id,expires_at,arguments_sha256) VALUES(?,?,?,?,?,?,?)", (approval_id, auth["tenant"], execution_id, auth["sub"], approver_user_id, expires_at, digest))
            return None, None, {
                "execution_id": execution_id,
                "approval_id": approval_id,
                "approver_user_id": approver_user_id,
                "digest": digest,
                "risk_level": tool_row["risk_level"],
                "temporal_address": os.getenv("IPX_TEMPORAL_ADDRESS", "").strip(),
            }
        started = time.monotonic()
        try:
            if tool_row["transport"] == "builtin" and tool_name == "knowledge_search":
                kb_id = arguments["knowledge_base_id"]
                owned_kb(db, auth["tenant"], kb_id)
                query = arguments["query"]
                limit = int(arguments.get("limit", 5))
                answer_result = knowledge_answer(
                    db, auth["tenant"], kb_id, query, limit, auth["sub"], agent["id"],
                )
                payload = {"question": query, "answer": answer_result["answer"], "citations": answer_result["citations"]}
            elif tool_row["transport"] == "mcp":
                payload = dispatch_remote_tool(
                    db, auth["tenant"], tool_row, arguments,
                    {"tenant_id": auth["tenant"], "user_id": auth["sub"], "agent_id": agent["id"]},
                    _internal_secret(), execution_id,
                )["result"]
            elif tool_row["transport"] == "device":
                # 设备离线时这里抛 DeviceError，落成一次失败的执行记录，
                # 而不是静默回退到服务端执行。
                from services.agent_runtime.device_catalog import route_for_tool

                route = route_for_tool(db, auth["tenant"], str(tool_row["id"]))
                payload = call_device_tool(
                    auth["tenant"], tool_name, arguments, run_id=execution_id,
                    device_id=route.get("device_id") if route else None,
                    route=route,
                )
            else:
                raise RuntimeError("Tool transport is unavailable")
            duration_ms = int((time.monotonic() - started) * 1000)
            encoded = json.dumps(payload, ensure_ascii=False, default=str)
            db.execute("UPDATE tool_executions SET status='completed',result_json=?,duration_ms=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (json.dumps(redact_json(payload), ensure_ascii=False, default=str), duration_ms, execution_id))
            audit(db, auth, "tool.execution.completed", "tool_execution", execution_id, {"tool": tool_name, "duration_ms": duration_ms})
            db.commit()
            return None, {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, default=str)}], "structuredContent": payload, "isError": False}, None
        except Exception as error:
            duration_ms = int((time.monotonic() - started) * 1000)
            db.execute("UPDATE tool_executions SET status='failed',error=?,duration_ms=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], duration_ms, execution_id))
            audit(db, auth, "tool.execution.failed", "tool_execution", execution_id, {"tool": tool_name})
            db.commit()
            return None, {"content": [{"type": "text", "text": "Tool execution failed"}], "isError": True}, None

    def _finish_approval(pending: dict) -> dict:
        """审批流启动之后的收尾段：审计、提交与通知。"""
        execution_id, approval_id = pending["execution_id"], pending["approval_id"]
        audit(db, auth, "tool.approval.requested", "tool_execution", execution_id, {"approval_id": approval_id, "tool": tool_name})
        db.commit()
        try:
            from services.api.push import notify_approval_created

            notify_approval_created(
                db,
                tenant_id=str(auth["tenant"]),
                user_id=str(pending["approver_user_id"]),
                approval_id=approval_id,
                tool_name=tool_name,
                risk_level=pending["risk_level"],
            )
        except Exception:
            pass
        return {"content": [{"type": "text", "text": f"Approval required. Approval ID: {approval_id}"}], "structuredContent": {"approval_required": True, "approval_id": approval_id}, "isError": False}

    if method == "initialize":
        requested = params.get("protocolVersion", protocol)
        if requested not in MCP_PROTOCOL_VERSIONS:
            return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "Unsupported MCP protocol version"}})
        result = {"protocolVersion": requested, "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "ipx-agent-runtime", "version": request.app.version}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = await run_in_threadpool(_list_tools)
    elif method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not isinstance(arguments, dict):
            return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "Unknown tool or invalid arguments"}})
        response, result, pending = await run_in_threadpool(_call_tool)
        if response is not None:
            return response
        if pending is not None:
            if pending["temporal_address"]:
                try:
                    from temporalio.client import Client
                    from services.approval_workflow.workflow import ApprovalWorkflow, ApprovalRequest
                    client = await Client.connect(pending["temporal_address"])
                    await client.start_workflow(
                        ApprovalWorkflow.run,
                        ApprovalRequest(pending["approval_id"], auth["tenant"], pending["execution_id"], pending["digest"], 600),
                        id=f"ipx-approval-{pending['approval_id']}",
                        task_queue=os.getenv("IPX_TEMPORAL_TASK_QUEUE", "ipx-approvals"),
                    )
                except Exception:
                    await run_in_threadpool(db.rollback)
                    return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": "Approval workflow is unavailable; no tool was queued"}})
            result = await run_in_threadpool(_finish_approval, pending)
    else:
        return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "Method not found"}})
    if request_id is None:
        return Response(status_code=202)
    return JSONResponse({"jsonrpc": "2.0", "id": request_id, "result": result}, headers={"MCP-Protocol-Version": protocol})


@router.get("/api/mcp")
def mcp_get_not_supported(auth=Depends(current_user)):
    return Response(status_code=405, headers={"Allow": "POST"})

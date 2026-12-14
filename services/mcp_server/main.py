from __future__ import annotations

import base64
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from services.api.database import connect, is_integrity_error
from services.api.hybrid_retrieval import retrieve
from services.model_gateway.answer import generate_answer, stream_answer
from services.mcp_server.auth import (
    HEADER_VERSION,
    SIGNATURE_VERSION,
    SUPPORTED_SIGNATURE_VERSIONS,
    context_from_headers,
    verify_signature,
)
from services.agent_runtime.approval_gate import needs_approval
from services.agent_runtime.redaction import redact_json
from services.api.secrets import secret, validate_startup

Principal = dict[str, str]
current_principal: ContextVar[Principal | None] = ContextVar("ipx_mcp_principal", default=None)


def _allow_host(host: str) -> bool:
    allowed = {value.strip().lower() for value in os.getenv("IPX_MCP_ALLOWED_HOSTS", "mcp-server:8104,localhost:8104").split(",") if value.strip()}
    return host.lower() in allowed


def _allow_origin(origin: str) -> bool:
    # MCP clients without a browser Origin are valid. Browser clients must be
    # explicitly allowed to prevent cross-origin DNS-rebinding requests.
    if not origin:
        return True
    allowed = {value.strip().rstrip("/").lower() for value in os.getenv("IPX_MCP_ALLOWED_ORIGINS", "").split(",") if value.strip()}
    return origin.rstrip("/").lower() in allowed


def _claim_nonce(nonce: str, ttl: int = 300) -> bool:
    db = connect()
    try:
        now = int(time.time())
        db.execute("DELETE FROM mcp_request_nonces WHERE expires_at<?", (now,))
        try:
            db.execute("INSERT INTO mcp_request_nonces(nonce,expires_at) VALUES(?,?)", (nonce, now + ttl))
            db.commit()
            return True
        except Exception as error:
            if not is_integrity_error(error):
                raise
            db.rollback()
            return False
    finally:
        db.close()


class HmacAuthMiddleware:
    """Validate signed gateway identity on every MCP POST; nonce replay is persisted."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope.get("path") == "/health":
            await self.app(scope, receive, send)
            return
        headers = {key.decode("latin1").lower(): value.decode("latin1") for key, value in scope.get("headers", [])}
        host = headers.get("host", "")
        if not _allow_host(host):
            await self._reject(send, 421, "Host is not allowed")
            return
        if not _allow_origin(headers.get("origin", "")):
            await self._reject(send, 403, "Origin is not allowed")
            return
        body_parts = []
        more_body = True
        while more_body:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            body_parts.append(event.get("body", b""))
            more_body = event.get("more_body", False)
            if sum(map(len, body_parts)) > 2 * 1024 * 1024:
                await self._reject(send, 413, "MCP request exceeds 2 MiB")
                return
        body = b"".join(body_parts)
        version = headers.get(HEADER_VERSION, "")
        signature = headers.get("x-ipx-signature", "")
        hmac_secret = secret("IPX_INTERNAL_HMAC_SECRET")
        context = context_from_headers(headers)
        try:
            timestamp_int = int(context.timestamp)
        except ValueError:
            timestamp_int = 0
        if version not in SUPPORTED_SIGNATURE_VERSIONS:
            await self._reject(send, 401, f"Unsupported signature version, expected {SIGNATURE_VERSION}")
            return
        if not hmac_secret or context.missing_required_fields() or abs(int(time.time()) - timestamp_int) > 300:
            await self._reject(send, 401, "Invalid internal identity")
            return
        path = scope.get("path", "/")
        if not verify_signature(hmac_secret, context, scope["method"], path, body, signature):
            await self._reject(send, 401, "Invalid internal signature")
            return
        if not _claim_nonce(context.nonce):
            await self._reject(send, 401, "Request nonce has already been used")
            return
        principal_token = current_principal.set(
            {"tenant": context.tenant_id, "sub": context.user_id, "agent_id": context.agent_id,
             "approval_id": context.approval_id}
        )
        delivered = False

        async def replay_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        try:
            await self.app(scope, replay_receive, send)
        finally:
            current_principal.reset(principal_token)

    @staticmethod
    async def _reject(send, status: int, message: str):
        payload = json.dumps({"detail": message}).encode()
        await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]})
        await send({"type": "http.response.body", "body": payload})


mcp = FastMCP(
    "ipx-tool-platform", stateless_http=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=[value.strip() for value in os.getenv("IPX_MCP_ALLOWED_HOSTS", "mcp-server:8104,localhost:8104").split(",") if value.strip()],
        allowed_origins=[value.strip() for value in os.getenv("IPX_MCP_ALLOWED_ORIGINS", "").split(",") if value.strip()],
    ),
)


def _principal() -> Principal:
    principal = current_principal.get()
    if principal is None:
        raise PermissionError("An authenticated IPX principal is required")
    return principal


async def _report_delta(ctx: Context | None, progress: int, text: str) -> None:
    """Send one piece of the answer as a progress notification.

    The notification is tied to the request that asked for the answer, so it
    arrives on that very request's event stream. The usual
    ``ctx.report_progress`` would put it on the session's standalone
    notification stream, which does not exist here: the MCP server runs in
    stateless mode and closes every session when the request ends.

    A client that did not ask for progress gets nothing: the notification
    needs a progress token, and the token only exists when the request
    carried one.
    """
    if ctx is None:
        return
    meta = ctx.request_context.meta
    token = meta.progressToken if meta else None
    if token is None:
        return
    from mcp import types

    await ctx.request_context.session.send_notification(
        types.ServerNotification(
            types.ProgressNotification(
                params=types.ProgressNotificationParams(
                    progressToken=token,
                    progress=float(progress),
                    total=None,
                    message=text,
                )
            )
        ),
        related_request_id=ctx.request_id,
    )


def _assert_signed_agent(principal: Principal, agent_id: str) -> str:
    """Reject an Agent argument that differs from the signed Agent identity."""
    signed = principal.get("agent_id", "")
    if not signed:
        raise PermissionError("The request context carries no signed Agent identity")
    if agent_id != signed:
        raise PermissionError("The requested Agent does not match the signed call context")
    return signed


def _binding(db, agent_id: str, tenant_id: str, tool_name: str):
    row = db.execute(
        "SELECT t.id,t.name,t.description,t.risk_level,b.requires_approval FROM agent_tool_bindings b "
        "JOIN agent_definitions a ON a.id=b.agent_id AND a.tenant_id=b.tenant_id "
        "JOIN tool_definitions t ON t.id=b.tool_id AND t.tenant_id=b.tenant_id "
        "WHERE b.agent_id=? AND b.tenant_id=? AND b.enabled=TRUE AND a.status='active' "
        "AND t.name=? AND t.enabled=TRUE",
        (agent_id, tenant_id, tool_name),
    ).fetchone()
    if not row:
        raise PermissionError("The tool is not bound to this Agent")
    if needs_approval(row["risk_level"], bool(row["requires_approval"])):
        raise PermissionError("This tool requires an approved execution grant")
    return row


@mcp.tool()
async def knowledge_search(
    agent_id: str,
    knowledge_base_id: str,
    query: str,
    limit: int = 5,
    ctx: Context = None,
) -> dict[str, Any]:
    """Search indexed enterprise knowledge accessible to the authenticated tenant.

    The answer is written out while it is generated: every chunk is reported
    as an MCP progress notification. Clients that do not send a progress token
    simply get the whole answer at the end, exactly as before.
    """
    principal = _principal()
    if not 1 <= limit <= 20 or len(query.strip()) < 2:
        raise ValueError("query must contain at least two characters and limit must be 1..20")
    agent_id = _assert_signed_agent(principal, agent_id)
    db = connect(principal["tenant"])
    execution_id = str(uuid.uuid4())
    started = time.monotonic()
    arguments = {"agent_id": agent_id, "knowledge_base_id": knowledge_base_id, "query": query, "limit": limit}
    try:
        _binding(db, agent_id, principal["tenant"], "knowledge_search")
        kb = db.execute("SELECT id FROM knowledge_bases WHERE id=? AND tenant_id=?", (knowledge_base_id, principal["tenant"])).fetchone()
        if not kb:
            raise PermissionError("Knowledge base is not available to this tenant")
        tool = db.execute("SELECT id FROM tool_definitions WHERE tenant_id=? AND name='knowledge_search' AND version='1.0.0'", (principal["tenant"],)).fetchone()
        db.execute("INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,tool_name,status,arguments_json) VALUES(?,?,?,?,?,'knowledge_search','running',?)", (execution_id, principal["tenant"], agent_id, tool["id"] if tool else None, principal["sub"], json.dumps(redact_json(arguments))))
        db.commit()
        citations = retrieve(db, principal["tenant"], knowledge_base_id, query, limit,
                             user_id=principal.get("sub"))
        from services.api.document_acl import filter_visible_hits

        citations = filter_visible_hits(db, principal["tenant"], principal.get("sub"), citations)
        from services.context_engine.bundle import build_context

        bundle = build_context(db, principal["tenant"], query, principal.get("sub"), agent_id)
        progress = 0

        async def publish(text: str) -> None:
            nonlocal progress
            progress += 1
            await _report_delta(ctx, progress, text)

        answer = await stream_answer(
            db, principal["tenant"], query, citations,
            facts=bundle.facts_lines, instructions=bundle.instructions,
            on_delta=publish,
        )
        result = {"query": query, **answer}
        elapsed = int((time.monotonic() - started) * 1000)
        db.execute("UPDATE tool_executions SET status='completed',result_json=?,duration_ms=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (json.dumps(redact_json(result), ensure_ascii=False, default=str), elapsed, execution_id))
        db.commit()
        return result
    except Exception as error:
        db.execute("UPDATE tool_executions SET status='failed',error=?,duration_ms=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], int((time.monotonic() - started) * 1000), execution_id))
        db.commit()
        raise
    finally:
        db.close()


@mcp.tool()
async def web_search(agent_id: str, query: str, limit: int = 5) -> dict[str, Any]:
    """Search the public web. Only available when IPX_WEB_SEARCH_ENABLED is on."""
    principal = _principal()
    if len(query.strip()) < 2 or not 1 <= limit <= 10:
        raise ValueError("query must contain at least two characters and limit must be 1..10")
    agent_id = _assert_signed_agent(principal, agent_id)
    db = connect(principal["tenant"])
    try:
        _binding(db, agent_id, principal["tenant"], "web_search")
    finally:
        db.close()
    from services.web_search.tools import web_search as search_web

    return await search_web(query, limit)


@mcp.tool()
async def web_fetch(agent_id: str, url: str) -> dict[str, Any]:
    """Fetch a public web page and extract its main text."""
    principal = _principal()
    agent_id = _assert_signed_agent(principal, agent_id)
    db = connect(principal["tenant"])
    try:
        _binding(db, agent_id, principal["tenant"], "web_fetch")
    finally:
        db.close()
    from services.web_search.tools import web_fetch as fetch_web

    return await fetch_web(url)


@mcp.tool()
async def web_research(agent_id: str, question: str) -> dict[str, Any]:
    """Multi-step web research with verified citations."""
    principal = _principal()
    if len(question.strip()) < 4:
        raise ValueError("question must contain at least four characters")
    agent_id = _assert_signed_agent(principal, agent_id)
    db = connect(principal["tenant"])
    try:
        _binding(db, agent_id, principal["tenant"], "web_research")
    finally:
        db.close()
    from services.web_search.tools import web_research as research_web

    return await research_web(question)


@mcp.tool()
def workspace_write(agent_id: str, path: str, content: str, encoding: str = "utf8", append: bool = False) -> dict[str, Any]:
    """Write or append a file inside the Agent workspace (relative paths only)."""
    principal = _principal()
    agent_id = _assert_signed_agent(principal, agent_id)
    if encoding not in {"utf8", "base64"}:
        raise ValueError("encoding must be utf8 or base64")
    payload = base64.b64decode(content, validate=True) if encoding == "base64" else content.encode("utf-8")
    db = connect(principal["tenant"])
    try:
        _binding(db, agent_id, principal["tenant"], "workspace_write")
        from services.workspace import store as workspace_store

        workspace = workspace_store.ensure_workspace(db, principal["tenant"], principal.get("sub"), agent_id)
        return workspace_store.write_file(db, workspace, path, payload, append=append)
    finally:
        db.close()


@mcp.tool()
def workspace_read(agent_id: str, path: str, max_bytes: int = 65536) -> dict[str, Any]:
    """Read a file from the Agent workspace."""
    principal = _principal()
    agent_id = _assert_signed_agent(principal, agent_id)
    db = connect(principal["tenant"])
    try:
        _binding(db, agent_id, principal["tenant"], "workspace_read")
        from services.workspace import store as workspace_store

        workspace = workspace_store.ensure_workspace(db, principal["tenant"], principal.get("sub"), agent_id)
        return workspace_store.read_file(db, workspace, path, max_bytes=max_bytes)
    finally:
        db.close()


@mcp.tool()
def workspace_list(agent_id: str, path: str = "") -> dict[str, Any]:
    """List files in the Agent workspace, with current usage."""
    principal = _principal()
    agent_id = _assert_signed_agent(principal, agent_id)
    db = connect(principal["tenant"])
    try:
        _binding(db, agent_id, principal["tenant"], "workspace_list")
        from services.workspace import store as workspace_store

        workspace = workspace_store.ensure_workspace(db, principal["tenant"], principal.get("sub"), agent_id)
        return workspace_store.list_files(db, workspace, path)
    finally:
        db.close()


@mcp.tool()
def publish_artifact(agent_id: str, name: str, filename: str = "", media_type: str = "",
                     path: str = "", content: str = "") -> dict[str, Any]:
    """Publish a deliverable from a workspace file or inline content."""
    principal = _principal()
    agent_id = _assert_signed_agent(principal, agent_id)
    if len(name.strip()) < 1:
        raise ValueError("name is required")
    db = connect(principal["tenant"])
    try:
        _binding(db, agent_id, principal["tenant"], "publish_artifact")
        from services.artifacts import magic as artifact_magic
        from services.artifacts import store as artifact_store
        from services.workspace import store as workspace_store

        workspace = workspace_store.ensure_workspace(db, principal["tenant"], principal.get("sub"), agent_id)
        if path:
            stored = workspace_store.read_file(db, workspace, path, max_bytes=artifact_store.max_bytes())
            if stored["truncated"]:
                raise ValueError("workspace file exceeds the artifact size limit")
            payload = (base64.b64decode(stored["content"]) if stored["encoding"] == "base64"
                       else stored["content"].encode("utf-8"))
            stored_name = os.path.basename(path) or f"{name}.txt"
        elif content:
            payload = content.encode("utf-8")
            stored_name = filename or f"{name}.md"
        else:
            raise ValueError("publish_artifact requires either path or content")
        return artifact_store.publish(
            db, principal["tenant"], principal.get("sub"), name=name, filename=stored_name,
            media_type=artifact_magic.media_type_for_filename(stored_name, media_type), payload=payload,
            agent_id=agent_id, workspace_id=str(workspace["id"]),
        )
    finally:
        db.close()


@mcp.tool()
def list_agent_tools(agent_id: str) -> list[dict[str, Any]]:
    """List the tools explicitly bound to an Agent for the authenticated tenant."""
    principal = _principal()
    agent_id = _assert_signed_agent(principal, agent_id)
    db = connect(principal["tenant"])
    try:
        agent = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'", (agent_id, principal["tenant"])).fetchone()
        if not agent:
            raise PermissionError("Agent is not available to this tenant")
        rows = db.execute("SELECT t.name,t.version,t.description,t.input_schema_json FROM agent_tool_bindings b JOIN tool_definitions t ON t.id=b.tool_id WHERE b.agent_id=? AND b.tenant_id=? AND b.enabled=TRUE AND t.enabled=TRUE ORDER BY t.name", (agent_id, principal["tenant"])).fetchall()
        return [{"name": row["name"], "version": row["version"], "description": row["description"], "inputSchema": json.loads(row["input_schema_json"])} for row in rows]
    finally:
        db.close()


@mcp.tool()
def get_agent_run(run_id: str) -> dict[str, Any]:
    """Read an Agent run created by the authenticated user in the current tenant."""
    principal = _principal()
    db = connect(principal["tenant"])
    try:
        run = db.execute("SELECT id,status,question,answer,error,created_at,updated_at FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=?", (run_id, principal["tenant"], principal["sub"])).fetchone()
        if not run:
            raise PermissionError("Agent run is not available to this user")
        steps = db.execute("SELECT step_index,tool_name,status,result_json,error FROM agent_run_steps WHERE run_id=? ORDER BY step_index", (run_id,)).fetchall()
        return {**dict(run), "steps": [{**dict(step), "result": json.loads(step["result_json"])} for step in steps]}
    finally:
        db.close()


async def health(_: Request):
    return JSONResponse({"status": "ok", "service": "ipx-mcp-server"})


@asynccontextmanager
async def lifespan(_):
    # 每个 MCP 请求都用 IPX_INTERNAL_HMAC_SECRET 验签：密钥缺失或不安全时在
    # 启动阶段就失败，而不是让服务起来之后每个请求都 401。
    validate_startup(required=("IPX_INTERNAL_HMAC_SECRET",))
    async with mcp.session_manager.run():
        yield


sdk_app = mcp.streamable_http_app()
app = Starlette(routes=[Route("/health", health, methods=["GET"]), Mount("/", app=sdk_app)], middleware=[Middleware(HmacAuthMiddleware)], lifespan=lifespan)

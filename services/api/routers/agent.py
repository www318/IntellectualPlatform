"""Agent definitions, tool bindings, tool executions and Agent runs."""
from __future__ import annotations

import base64
import json
import os
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query

from services.agent_runtime.approval_gate import snapshot_digest
from services.agent_runtime.core import RunState, ToolRegistry
from services.agent_runtime.durable import durable_executor, load_checkpoint, save_checkpoint
from services.agent_runtime.execution import make_executor, result_to_answer, result_to_citations
from services.agent_runtime.mcp_client import call_ipx_tool
from services.agent_runtime.mcp_gateway import dispatch_remote_tool
from services.agent_runtime.orchestrator import Plan, PlanStep, execute_plan, summarize
from services.agent_runtime.planner import build_plan
from services.api import document_versions
from services.api.database import get_db
from services.api.document_acl import visible_document_ids
from services.api.routers.common import audit, db_datetime, knowledge_answer, owned_kb, require_admin
from services.api.routers.models import (
    AgentCreateRequest,
    AgentRunRequest,
    AgentToolBindingRequest,
    QueryRequest,
    ToolApprovalDecisionRequest,
)
from services.api.security import current_user
from services.model_gateway.planner import planner_for
from services.api.secrets import secret

router = APIRouter()

WEB_TOOL_NAMES = {"web_search", "web_fetch", "web_research"}
WORKSPACE_TOOL_NAMES = {"workspace_write", "workspace_read", "workspace_list", "publish_artifact"}


@router.get("/api/agent/tools")
def list_builtin_agent_tools(auth=Depends(current_user)):
    registry = ToolRegistry()
    registry.register(
        "knowledge_search", "Search authorized documents in the selected knowledge base", lambda **_: None,
        {"type": "object", "properties": {"question": {"type": "string", "minLength": 2}}, "required": ["question"], "additionalProperties": False},
    )
    registry.register(
        "compare_versions",
        "Compare two versions of the same document and summarise what changed",
        lambda **_: None,
        {"type": "object", "properties": {
            "document_id": {"type": "string"},
            "filename": {"type": "string"},
            "from_version": {"type": "integer", "minimum": 1},
            "to_version": {"type": "integer", "minimum": 1},
        }, "additionalProperties": False},
    )
    registry.register(
        "web_search", "Search the public web and return ranked results",
        lambda **_: None,
        {"type": "object", "properties": {"query": {"type": "string", "minLength": 2},
                                         "limit": {"type": "integer", "minimum": 1, "maximum": 10}},
         "required": ["query"], "additionalProperties": False},
    )
    registry.register(
        "web_fetch", "Fetch a public web page and extract its main text",
        lambda **_: None,
        {"type": "object", "properties": {"url": {"type": "string", "minLength": 8, "maxLength": 2048}},
         "required": ["url"], "additionalProperties": False},
    )
    registry.register(
        "web_research", "Research a question on the public web with verified citations",
        lambda **_: None,
        {"type": "object", "properties": {"question": {"type": "string", "minLength": 4, "maxLength": 2000}},
         "required": ["question"], "additionalProperties": False},
    )
    registry.register(
        "workspace_write", "Write or append a file inside the Agent workspace",
        lambda **_: None,
        {"type": "object", "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 240},
                                          "content": {"type": "string"},
                                          "encoding": {"type": "string", "enum": ["utf8", "base64"]},
                                          "append": {"type": "boolean"}},
         "required": ["path", "content"], "additionalProperties": False},
    )
    registry.register(
        "workspace_read", "Read a file from the Agent workspace",
        lambda **_: None,
        {"type": "object", "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 240},
                                          "max_bytes": {"type": "integer", "minimum": 1, "maximum": 1048576}},
         "required": ["path"], "additionalProperties": False},
    )
    registry.register(
        "workspace_list", "List files in the Agent workspace",
        lambda **_: None,
        {"type": "object", "properties": {"path": {"type": "string", "maxLength": 240}},
         "additionalProperties": False},
    )
    registry.register(
        "publish_artifact", "Publish a deliverable as a versioned artifact with a download link",
        lambda **_: None,
        {"type": "object", "properties": {"name": {"type": "string", "minLength": 2, "maxLength": 200},
                                          "filename": {"type": "string", "maxLength": 255},
                                          "media_type": {"type": "string", "maxLength": 160},
                                          "path": {"type": "string", "maxLength": 240},
                                          "content": {"type": "string"}},
         "required": ["name"], "additionalProperties": False},
    )
    return {"tools": registry.describe()}


@router.get("/api/tool-registry")
def list_tool_registry(auth=Depends(current_user), db=Depends(get_db)):
    tools = db.execute(
        "SELECT id,name,version,description,input_schema_json,transport,server_id,enabled,risk_level,created_at "
        "FROM tool_definitions WHERE tenant_id=? ORDER BY name,version DESC", (auth["tenant"],)
    ).fetchall()
    return [{**dict(tool), "input_schema": json.loads(tool["input_schema_json"])} for tool in tools]


@router.get("/api/agents")
def list_agents(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute("SELECT id,name,description,status,max_steps,created_at FROM agent_definitions WHERE tenant_id=? ORDER BY created_at", (auth["tenant"],)).fetchall()
    return [dict(row) for row in rows]


@router.get("/api/agents/directory")
def agent_directory(auth=Depends(current_user), db=Depends(get_db)):
    """Employee-facing directory: what each Agent can do and when it last ran.

    Kept separate from /api/agents so the admin tool-binding view stays a
    configuration concern while this one answers "谁的活该派给谁".
    """
    rows = db.execute(
        "SELECT a.id,a.name,a.description,a.status,a.max_steps,a.created_at,"
        "(SELECT COUNT(*) FROM agent_tool_bindings b WHERE b.agent_id=a.id AND b.enabled) AS tool_count,"
        "(SELECT COUNT(*) FROM skill_definitions s WHERE s.tenant_id=a.tenant_id AND s.agent_id=a.id "
        " AND s.status='published') AS skill_count,"
        "(SELECT COUNT(*) FROM agent_schedules sc WHERE sc.tenant_id=a.tenant_id AND sc.agent_id=a.id) AS schedule_count,"
        "(SELECT COUNT(*) FROM agent_runs r WHERE r.tenant_id=a.tenant_id AND r.agent_id=a.id) AS run_count,"
        "(SELECT r.status FROM agent_runs r WHERE r.tenant_id=a.tenant_id AND r.agent_id=a.id "
        " ORDER BY r.created_at DESC LIMIT 1) AS last_run_status,"
        "(SELECT r.created_at FROM agent_runs r WHERE r.tenant_id=a.tenant_id AND r.agent_id=a.id "
        " ORDER BY r.created_at DESC LIMIT 1) AS last_run_at "
        "FROM agent_definitions a WHERE a.tenant_id=? AND a.status='active' ORDER BY a.created_at",
        (auth["tenant"],),
    ).fetchall()
    tools: dict[str, list[str]] = {}
    for row in db.execute(
        "SELECT b.agent_id,t.name FROM agent_tool_bindings b "
        "JOIN tool_definitions t ON t.id=b.tool_id AND t.tenant_id=b.tenant_id "
        "WHERE b.tenant_id=? AND b.enabled ORDER BY t.name",
        (auth["tenant"],),
    ).fetchall():
        tools.setdefault(str(row["agent_id"]), []).append(row["name"])
    return [{**dict(row), "tools": tools.get(str(row["id"]), [])} for row in rows]


@router.post("/api/agents", status_code=201)
def create_agent(body: AgentCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    tool_ids = body.tool_ids
    if not tool_ids:
        default = db.execute("SELECT id FROM tool_definitions WHERE tenant_id=? AND name='knowledge_search' AND enabled=TRUE ORDER BY version DESC LIMIT 1", (auth["tenant"],)).fetchone()
        tool_ids = [default["id"]] if default else []
    if tool_ids:
        placeholders = ",".join("?" for _ in tool_ids)
        owned = db.execute(f"SELECT id FROM tool_definitions WHERE tenant_id=? AND enabled=TRUE AND id IN ({placeholders})", (auth["tenant"], *tool_ids)).fetchall()
        if len(owned) != len(set(tool_ids)):
            raise HTTPException(400, "One or more tools are unavailable in this tenant")
    agent_id = str(uuid.uuid4())
    try:
        db.execute("INSERT INTO agent_definitions(id,tenant_id,created_by,name,description,max_steps) VALUES(?,?,?,?,?,?)", (agent_id, auth["tenant"], auth["sub"], body.name.strip(), body.description, body.max_steps))
        for tool_id in set(tool_ids):
            db.execute("INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id) VALUES(?,?,?,?)", (str(uuid.uuid4()), auth["tenant"], agent_id, tool_id))
        audit(db, auth, "agent.create", "agent", agent_id, {"name": body.name})
        db.commit()
    except Exception as error:
        db.rollback()
        raise HTTPException(409, "Agent name already exists") from error
    return {"id": agent_id, "name": body.name, "status": "active", "tools": list(set(tool_ids))}


@router.put("/api/agents/{agent_id}/tools/{tool_id}")
def bind_agent_tool(agent_id: str, tool_id: str, body: AgentToolBindingRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    agent = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?", (agent_id, auth["tenant"])).fetchone()
    tool = db.execute("SELECT id FROM tool_definitions WHERE id=? AND tenant_id=? AND enabled=TRUE", (tool_id, auth["tenant"])).fetchone()
    if not agent or not tool:
        raise HTTPException(404, "Agent or tool not found")
    db.execute("INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) VALUES(?,?,?,?,?,?) ON CONFLICT(agent_id,tool_id) DO UPDATE SET enabled=excluded.enabled,requires_approval=excluded.requires_approval", (str(uuid.uuid4()), auth["tenant"], agent_id, tool_id, body.enabled, body.requires_approval))
    audit(db, auth, "agent.tool.bind", "agent", agent_id, {"tool_id": tool_id, "enabled": body.enabled, "requires_approval": body.requires_approval})
    db.commit()
    return {"agent_id": agent_id, "tool_id": tool_id, "enabled": body.enabled, "requires_approval": body.requires_approval}


@router.get("/api/tools")
def list_tenant_tools(auth=Depends(current_user), db=Depends(get_db)):
    """Every tool registered for this tenant, whether bound to an Agent or not."""
    rows = db.execute(
        "SELECT t.id,t.name,t.version,t.description,t.input_schema_json,t.risk_level,t.transport,t.remote_name,"
        "t.server_id,t.enabled,s.endpoint_url,(SELECT COUNT(*) FROM agent_tool_bindings b WHERE b.tool_id=t.id AND b.enabled=TRUE) "
        "AS binding_count FROM tool_definitions t LEFT JOIN mcp_servers s ON s.id=t.server_id "
        "WHERE t.tenant_id=? ORDER BY t.name,t.version",
        (auth["tenant"],),
    ).fetchall()
    return [
        {
            "tool_id": row["id"], "name": row["name"], "version": row["version"],
            "description": row["description"], "input_schema": json.loads(row["input_schema_json"]),
            "risk_level": row["risk_level"], "transport": row["transport"],
            "remote_name": row["remote_name"], "endpoint_url": row["endpoint_url"],
            "enabled": bool(row["enabled"]), "binding_count": row["binding_count"],
        }
        for row in rows
    ]


@router.get("/api/agents/{agent_id}/tools")
def list_agent_tools(agent_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """The tools bound to an Agent, with the schema the Agent may call."""
    rows = db.execute(
        "SELECT t.id,t.name,t.version,t.description,t.input_schema_json,t.risk_level,t.remote_name,t.transport,"
        "b.enabled,b.requires_approval,s.endpoint_url FROM agent_tool_bindings b "
        "JOIN tool_definitions t ON t.id=b.tool_id AND t.tenant_id=b.tenant_id "
        "LEFT JOIN mcp_servers s ON s.id=t.server_id "
        "WHERE b.agent_id=? AND b.tenant_id=? ORDER BY t.name",
        (agent_id, auth["tenant"]),
    ).fetchall()
    return [
        {
            "tool_id": row["id"], "name": row["name"], "version": row["version"],
            "description": row["description"], "input_schema": json.loads(row["input_schema_json"]),
            "risk_level": row["risk_level"], "transport": row["transport"],
            "remote_name": row["remote_name"], "endpoint_url": row["endpoint_url"],
            "enabled": bool(row["enabled"]), "requires_approval": bool(row["requires_approval"]),
        }
        for row in rows
    ]


@router.get("/api/tool-executions")
def list_tool_executions(limit: int = 100, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    limit = min(max(limit, 1), 500)
    rows = db.execute(
        "SELECT e.id,e.agent_id,e.run_id,e.requested_by,e.tool_name,e.tool_version,e.endpoint_url,e.status,"
        "e.arguments_json,e.result_json,e.error,e.duration_ms,e.created_at,e.completed_at,"
        "t.transport,t.risk_level "
        "FROM tool_executions e LEFT JOIN tool_definitions t ON t.id=e.tool_id "
        "WHERE e.tenant_id=? ORDER BY e.created_at DESC LIMIT ?",
        (auth["tenant"], limit),
    ).fetchall()
    return [{**dict(row), "arguments": json.loads(row["arguments_json"]), "result": json.loads(row["result_json"])} for row in rows]


@router.get("/api/tool-approvals")
def list_tool_approvals(auth=Depends(current_user), db=Depends(get_db)):
    """Approval inbox with requester/approver, execution and Feishu delivery state."""
    require_admin(db, auth)
    rows = db.execute(
        "SELECT a.id,a.execution_id,a.requested_by,a.resolved_by,a.approver_user_id,a.status,a.reason,"
        "a.expires_at,a.created_at,a.resolved_at,e.tool_name,e.arguments_json,e.status AS execution_status,"
        "e.result_json AS execution_result_json,e.error AS execution_error,e.completed_at AS execution_completed_at,"
        "t.risk_level,ru.email AS requested_email,au.email AS resolved_email,pu.email AS approver_email,"
        "CASE WHEN o.approval_id IS NULL THEN FALSE ELSE TRUE END AS feishu_origin,"
        "o.notified_at AS feishu_notified_at "
        "FROM tool_approvals a "
        "JOIN tool_executions e ON e.id=a.execution_id "
        "LEFT JOIN tool_definitions t ON t.id=e.tool_id "
        "LEFT JOIN users ru ON ru.id=a.requested_by "
        "LEFT JOIN users au ON au.id=a.resolved_by "
        "LEFT JOIN users pu ON pu.id=a.approver_user_id "
        "LEFT JOIN feishu_approval_origins o ON o.approval_id=a.id AND o.tenant_id=a.tenant_id "
        "WHERE a.tenant_id=? ORDER BY a.created_at DESC LIMIT 500",
        (auth["tenant"],),
    ).fetchall()
    result = []
    for row in rows:
        item = {
            **dict(row),
            "arguments": json.loads(row["arguments_json"]),
            "execution_result": json.loads(row["execution_result_json"] or "{}"),
            "feishu_origin": bool(row["feishu_origin"]),
        }
        item.pop("execution_result_json", None)
        result.append(item)
    return result


@router.post("/api/tool-approvals/{approval_id}/decision")
async def decide_tool_approval(approval_id: str, body: ToolApprovalDecisionRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    approval = db.execute("SELECT a.*,e.id AS execution_id,e.agent_id,e.tool_id,e.tool_name,e.arguments_json,e.tenant_id AS execution_tenant,t.transport,t.remote_name,t.version,t.input_schema_json,t.name AS tool_definition_name,s.endpoint_url,s.auth_env,s.protocol_version FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id LEFT JOIN tool_definitions t ON t.id=e.tool_id LEFT JOIN mcp_servers s ON s.id=t.server_id WHERE a.id=? AND a.tenant_id=?", (approval_id, auth["tenant"])).fetchone()
    if not approval:
        raise HTTPException(404, "Approval request not found")
    if approval["status"] != "pending":
        raise HTTPException(409, "Approval has already been resolved")
    # PostgreSQL returns uuid.UUID for these columns while the token identity is
    # text; comparing the raw values would silently disable both guards.
    if str(approval["requested_by"]) == str(auth["sub"]):
        raise HTTPException(403, "A different tenant administrator must resolve this approval")
    if approval["approver_user_id"] and str(approval["approver_user_id"]) != str(auth["sub"]):
        raise HTTPException(403, "This approval is assigned to another administrator")
    digest = snapshot_digest(approval["execution_tenant"], approval["requested_by"], approval["agent_id"], approval["tool_id"], approval["tool_name"], json.loads(approval["arguments_json"]))
    if not approval["arguments_sha256"] or digest != approval["arguments_sha256"]:
        raise HTTPException(409, "Approval arguments no longer match the requested snapshot")
    authorized = db.execute(
        "SELECT 1 FROM agent_tool_bindings b JOIN agent_definitions a ON a.id=b.agent_id "
        "JOIN tool_definitions t ON t.id=b.tool_id WHERE b.tenant_id=? AND b.agent_id=? "
        "AND b.tool_id=? AND b.enabled=TRUE AND a.tenant_id=? AND a.status='active' "
        "AND t.tenant_id=? AND t.name=? AND t.enabled=TRUE",
        (auth["tenant"], approval["agent_id"], approval["tool_id"], auth["tenant"], auth["tenant"], approval["tool_name"]),
    ).fetchone()
    if not authorized:
        raise HTTPException(409, "Agent tool authorization was revoked before approval execution")
    if db_datetime(approval["expires_at"]) < datetime.now(UTC):
        db.execute("UPDATE tool_approvals SET status='expired',resolved_by=?,resolved_at=CURRENT_TIMESTAMP WHERE id=?", (auth["sub"], approval_id))
        db.execute("UPDATE tool_executions SET status='expired',completed_at=CURRENT_TIMESTAMP WHERE id=?", (approval["execution_id"],))
        db.commit()
        raise HTTPException(410, "Approval request has expired")
    temporal_address = os.getenv("IPX_TEMPORAL_ADDRESS", "").strip()
    if temporal_address:
        try:
            from temporalio.client import Client
            from services.approval_workflow.workflow import ApprovalWorkflow
            client = await Client.connect(temporal_address)
            await client.get_workflow_handle(f"ipx-approval-{approval_id}").signal(
                ApprovalWorkflow.decide, args=[body.decision.upper(), approval["arguments_sha256"], auth["sub"]]
            )
        except Exception as error:
            raise HTTPException(503, "Approval workflow is unavailable; no tool was executed") from error
        audit(db, auth, "tool.approval.signaled", "tool_execution", approval["execution_id"], {"approval_id": approval_id, "decision": body.decision})
        db.commit()
        return {"approval_id": approval_id, "status": "decision_accepted", "workflow_id": f"ipx-approval-{approval_id}"}
    if body.decision == "rejected":
        changed = db.execute("UPDATE tool_approvals SET status='rejected',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (auth["sub"], body.reason, approval_id)).rowcount
        if changed != 1:
            db.rollback()
            raise HTTPException(409, "Approval has already been resolved")
        db.execute("UPDATE tool_executions SET status='rejected',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (body.reason, approval["execution_id"]))
        audit(db, auth, "tool.approval.rejected", "tool_execution", approval["execution_id"], {"approval_id": approval_id, "reason": body.reason})
        db.commit()
        return {"approval_id": approval_id, "status": "rejected"}
    # Claim the approval before calling a potentially side-effecting remote MCP
    # tool. A second callback must never dispatch the same operation twice.
    changed = db.execute("UPDATE tool_approvals SET status='approved',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (auth["sub"], body.reason, approval_id)).rowcount
    if changed != 1:
        db.rollback()
        raise HTTPException(409, "Approval has already been resolved")
    db.execute("UPDATE tool_executions SET status='running' WHERE id=? AND status='waiting_approval'", (approval["execution_id"],))
    db.commit()
    try:
        arguments = json.loads(approval["arguments_json"])
        if approval["transport"] == "mcp":
            # The approval path must use the same gateway as the runtime path:
            # otherwise an approved call would skip schema validation, the
            # circuit breaker and the audited tool version.
            result = dispatch_remote_tool(
                db, auth["tenant"],
                {
                    "id": approval["tool_id"], "name": approval["tool_definition_name"],
                    "version": approval["version"], "remote_name": approval["remote_name"],
                    "input_schema_json": approval["input_schema_json"],
                    "endpoint_url": approval["endpoint_url"], "auth_env": approval["auth_env"],
                },
                arguments,
                {"tenant_id": auth["tenant"], "user_id": auth["sub"],
                 "agent_id": str(approval["agent_id"]), "approval_id": approval_id},
                secret("IPX_INTERNAL_HMAC_SECRET"), approval["execution_id"],
            )["result"]
        elif approval["tool_name"] == "knowledge_search":
            owned_kb(db, auth["tenant"], arguments["knowledge_base_id"])
            from services.agent_runtime.memory import memory_context

            memory = memory_context(db, auth["tenant"], auth["sub"], str(approval["agent_id"]))
            result = knowledge_answer(
                db, auth["tenant"], arguments["knowledge_base_id"], arguments["query"],
                int(arguments.get("limit", 5)), auth["sub"], str(approval["agent_id"]), memory,
            )
        else:
            raise RuntimeError("Tool transport is not available")
    except Exception as error:
        db.execute("UPDATE tool_executions SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], approval["execution_id"]))
        audit(db, auth, "tool.approval.execution_failed", "tool_execution", approval["execution_id"], {"approval_id": approval_id})
        db.commit()
        raise HTTPException(502, "Approved tool execution failed") from error
    encoded = json.dumps(result, ensure_ascii=False, default=str)
    db.execute("UPDATE tool_executions SET status='completed',result_json=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (encoded, approval["execution_id"]))
    audit(db, auth, "tool.approval.approved", "tool_execution", approval["execution_id"], {"approval_id": approval_id})
    db.commit()
    return {"approval_id": approval_id, "status": "approved", "result": result}


async def dispatch_approval(db, tenant_id: str, approval_id: str, run_id: str) -> None:
    """Hand a paused run's approval to the Temporal workflow that owns it.

    Without the workflow there is nothing to signal, so a dispatch failure is
    reported instead of promising a decision nobody can make.
    """
    row = db.execute(
        "SELECT execution_id, arguments_sha256 FROM tool_approvals WHERE id=? AND tenant_id=?",
        (approval_id, tenant_id),
    ).fetchone()
    if not row:
        return
    try:
        from services.approval_workflow.dispatch import start_approval_workflow

        await start_approval_workflow(
            approval_id, tenant_id, str(row["execution_id"]), str(row["arguments_sha256"])
        )
    except Exception as error:
        db.execute("UPDATE tool_approvals SET status='expired' WHERE id=?", (approval_id,))
        db.execute(
            "UPDATE tool_executions SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?",
            (f"approval dispatch failed: {error}"[:1000], row["execution_id"]),
        )
        db.execute("UPDATE agent_runs SET status=?,error=? WHERE id=?", ("failed", str(error)[:1000], run_id))
        db.commit()
        raise HTTPException(503, "Approval workflow is unavailable; the run was not dispatched") from error


def load_bound_tools(db, tenant_id: str, agent_id: str) -> list[dict]:
    """The tools bound to an Agent, in the shape the selector expects."""
    rows = db.execute(
        "SELECT t.id,t.name,t.version,t.description,t.input_schema_json,t.risk_level,t.transport,t.remote_name,"
        "t.server_id,b.requires_approval,s.endpoint_url FROM agent_tool_bindings b "
        "JOIN tool_definitions t ON t.id=b.tool_id AND t.tenant_id=b.tenant_id "
        "LEFT JOIN mcp_servers s ON s.id=t.server_id "
        "WHERE b.agent_id=? AND b.tenant_id=? AND b.enabled=TRUE AND t.enabled=TRUE ORDER BY t.name",
        (agent_id, tenant_id),
    ).fetchall()
    return [
        {
            "id": row["id"], "name": row["name"], "version": row["version"],
            "description": row["description"], "input_schema": json.loads(row["input_schema_json"]),
            "risk_level": row["risk_level"], "transport": row["transport"],
            "remote_name": row["remote_name"], "server_id": row["server_id"],
            "endpoint_url": row["endpoint_url"], "requires_approval": bool(row["requires_approval"]),
            "enabled": True,
        }
        for row in rows
    ]


@router.get("/api/model-usage")
def model_usage_report(days: int = 7, auth=Depends(current_user), db=Depends(get_db)):
    """Tenant-scoped LLM spend, grouped by purpose and model.

    This is the accounting surface for ``model_usage``: every answer, planner
    and rerank call is recorded with its token counts, so an operator can see
    what the tenant consumed without reading logs.
    """
    require_admin(db, auth)
    days = max(1, min(days, 90))
    rows = db.execute(
        "SELECT purpose,model,COUNT(*) AS calls,COALESCE(SUM(prompt_tokens),0) AS prompt_tokens,"
        "COALESCE(SUM(completion_tokens),0) AS completion_tokens,"
        "COALESCE(SUM(latency_ms),0) AS latency_ms,"
        "SUM(CASE WHEN status='ok' THEN 1 ELSE 0 END) AS ok_calls "
        "FROM model_usage WHERE tenant_id=? AND created_at >= ? "
        "GROUP BY purpose,model ORDER BY calls DESC",
        (auth["tenant"], db_datetime(datetime.now(UTC) - timedelta(days=days))),
    ).fetchall()
    items = [
        {
            "purpose": row["purpose"], "model": row["model"], "calls": int(row["calls"]),
            "prompt_tokens": int(row["prompt_tokens"]), "completion_tokens": int(row["completion_tokens"]),
            "latency_ms": int(row["latency_ms"]), "ok_calls": int(row["ok_calls"] or 0),
        }
        for row in rows
    ]
    return {
        "days": days,
        "total_calls": sum(item["calls"] for item in items),
        "total_prompt_tokens": sum(item["prompt_tokens"] for item in items),
        "total_completion_tokens": sum(item["completion_tokens"] for item in items),
        "items": items,
    }


def agent_max_steps(db, agent_id: str) -> int:
    """Planner budget configured on the Agent (clamped by the planner itself)."""
    row = db.execute("SELECT max_steps FROM agent_definitions WHERE id=?", (agent_id,)).fetchone()
    try:
        return max(1, int(row["max_steps"])) if row else 6
    except (KeyError, IndexError, TypeError, ValueError):
        return 6


def _compare_versions_tool(db, auth, kb_id: str, arguments: dict) -> dict:
    """compare_versions 的实现：先定位用户有权看到的文档，再比对版本。

    Agent 通常拿不到文档 ID，所以支持按文件名定位；两者都没有时，如果知识库
    里只有一份文件存在多个版本，就默认用它。
    """
    try:
        target = document_versions.resolve_target(
            db, auth["tenant"], kb_id,
            document_id=str(arguments.get("document_id") or "").strip(),
            filename=str(arguments.get("filename") or "").strip(),
        )
    except document_versions.VersionNotFound as error:
        raise ValueError(str(error)) from error

    resolved_id = str(target["id"])
    if resolved_id not in visible_document_ids(db, auth["tenant"], auth["sub"], [resolved_id]):
        raise ValueError("document is not visible to this user")

    def _version(name: str) -> int | None:
        raw = arguments.get(name)
        if raw in (None, ""):
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be an integer") from None

    try:
        return document_versions.tool_payload(
            db, auth["tenant"], resolved_id,
            _version("from_version"), _version("to_version"),
        )
    except document_versions.VersionNotFound as error:
        raise ValueError(str(error)) from error


async def execute_agent_run(
    kb_id: str,
    body: QueryRequest,
    auth,
    db,
    existing_run_id: str | None = None,
    queue_only: bool = False,
    tool_policy: dict | None = None,
    parent_run_id: str | None = None,
    delegation_depth: int = 0,
    sandbox_profile: str = "standard",
):
    owned_kb(db, auth["tenant"], kb_id)
    existing = None
    if existing_run_id:
        existing = db.execute(
            "SELECT * FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=? AND knowledge_base_id=?",
            (existing_run_id, auth["tenant"], auth["sub"], kb_id),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Agent run not found")
        if existing["status"] == RunState.COMPLETED.value:
            return {"run_id": existing_run_id, "status": existing["status"], "answer": existing["answer"], "reused": True}
        if existing["status"] == "waiting_approval":
            raise HTTPException(409, "Run is awaiting an approval decision")
        body = QueryRequest(question=existing["question"], conversation_id=existing["conversation_id"], agent_id=existing["agent_id"])
    if body.agent_id:
        agent_row = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'", (body.agent_id, auth["tenant"])).fetchone()
    else:
        agent_row = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant' AND status='active'", (auth["tenant"],)).fetchone()
    if not agent_row:
        raise HTTPException(404, "Agent not found")
    agent_id = str(agent_row["id"])
    from services.agent_runtime.tool_policy import apply_sandbox, filter_tools, normalize_policy

    # A delegated child is always restricted, and a stored run keeps the
    # profile it was created with. The policy is clamped again here so a
    # resumed run cannot shed its sandbox.
    profile = (existing["sandbox_profile"] if existing else sandbox_profile) or "standard"
    profile = str(profile).strip().lower()
    if profile not in {"standard", "restricted"}:
        raise HTTPException(422, "Unknown sandbox profile")
    depth = int(existing["delegation_depth"]) if existing else int(delegation_depth or 0)
    if not 0 <= depth <= 4:
        raise HTTPException(422, "Delegation depth is out of range")

    policy = normalize_policy(
        (tool_policy or {}).get("allowed_tools")
        if tool_policy is not None
        else (existing["allowed_tools"] if existing else []),
        (tool_policy or {}).get("max_risk_level")
        if tool_policy is not None
        else (existing["max_risk_level"] if existing else "CRITICAL"),
        bool((tool_policy or {}).get("exclude_approval_required")) if tool_policy is not None else False,
    )
    policy = apply_sandbox(policy, profile)
    bound_tools = filter_tools(
        load_bound_tools(db, auth["tenant"], agent_id),
        policy["allowed_tools"], policy["max_risk_level"], policy["exclude_approval_required"],
    )
    # 互联网工具常驻注册，但未启用时不让规划器看见：否则模型会规划出必然
    # 失败的一步，用户只看到「工具报错」而不是「功能未开启」。
    from services.web_search.config import web_search_enabled

    if not web_search_enabled():
        bound_tools = [tool for tool in bound_tools if tool.get("name") not in WEB_TOOL_NAMES]
    if not bound_tools:
        raise HTTPException(403, "No tool is allowed by this run policy")
    conversation_id = body.conversation_id or str(uuid.uuid4())
    if body.conversation_id:
        conversation = db.execute(
            "SELECT id FROM agent_conversations WHERE id=? AND tenant_id=? AND user_id=? AND knowledge_base_id=?",
            (conversation_id, auth["tenant"], auth["sub"], kb_id),
        ).fetchone()
        if not conversation:
            raise HTTPException(404, "Conversation not found")
    else:
        db.execute(
            "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) VALUES(?,?,?,?,?)",
            (conversation_id, auth["tenant"], auth["sub"], kb_id, body.question[:120]),
        )
    run_id = existing_run_id or str(uuid.uuid4())
    if not existing:
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,conversation_id,"
            "question,status,allowed_tools,max_risk_level,parent_run_id,delegation_depth,sandbox_profile) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id, auth["tenant"], auth["sub"], agent_id, kb_id, conversation_id,
                body.question, "queued" if queue_only else "running",
                policy["allowed_tools"], policy["max_risk_level"],
                parent_run_id, depth, profile,
            ),
        )
        db.execute(
            "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,sequence_no) "
            "VALUES(?,?,?,?,'user',?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
            (str(uuid.uuid4()), auth["tenant"], conversation_id, run_id, body.question, conversation_id),
        )
    else:
        db.execute("UPDATE agent_runs SET status='running',error='',updated_at=CURRENT_TIMESTAMP WHERE id=?", (run_id,))
    db.execute("UPDATE agent_conversations SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (conversation_id,))
    db.commit()
    from services.agent_runtime.memory import memory_context, remember_from_question
    from services.agent_runtime.skills import skill_instructions

    remember_from_question(db, auth["tenant"], auth["sub"], agent_id, conversation_id, run_id, body.question)
    memory = memory_context(db, auth["tenant"], auth["sub"], agent_id)
    skills_text = skill_instructions(db, auth["tenant"], body.question, auth["sub"], agent_id)
    planner_context = "\n\n".join(part for part in (memory, skills_text) if part)
    if queue_only:
        return {"run_id": run_id, "conversation_id": conversation_id, "status": "queued"}
    checkpoint = load_checkpoint(db, auth["tenant"], run_id, "planner:0")
    if checkpoint:
        body = QueryRequest(question=body.question, conversation_id=conversation_id, agent_id=agent_id, limit=int(checkpoint.get("limit", 5)))
        plan = Plan(steps=[PlanStep(**item) for item in checkpoint["steps"]], question=checkpoint["question"])
    else:
        planner = planner_for(db, auth["tenant"], bound_tools, max_steps=agent_max_steps(db, agent_id))
        if planner_context and planner is not None:
            base_planner = planner

            def planner_with_context(question: str, schemas: list[dict]) -> list[dict]:
                return base_planner(f"{question}\n\n{planner_context}", schemas)

            planner = planner_with_context
        plan = build_plan(body.question, bound_tools, planner)
        save_checkpoint(db, auth["tenant"], run_id, "planner:0", "PLANNER", {
            "question": body.question, "limit": body.limit, "steps": [step.__dict__ for step in plan.steps],
        })
    if not plan.steps:
        raise HTTPException(403, "No enabled tool is available for this Agent")
    # The knowledge base is implied by the endpoint, but an approval has to be
    # self-contained: once it pauses, the workflow executes the stored
    # arguments without the request context. Always overwrite the argument:
    # the planner may invent a placeholder such as "default", which would only
    # fail later inside the approval activity and leave the run stuck.
    for step in plan.steps:
        if step.tool == "knowledge_search":
            step.arguments["knowledge_base_id"] = kb_id
    hmac_secret = secret("IPX_INTERNAL_HMAC_SECRET")
    identity = {"tenant_id": auth["tenant"], "user_id": auth["sub"], "agent_id": agent_id}
    mcp_endpoint = os.getenv("IPX_MCP_SERVER_URL", "").strip()

    def _workspace_tool(tool_name: str, tool_arguments: dict) -> dict:
        """工作区与交付物：本地目录 + 对象存储，不经过 MCP。"""
        from services.artifacts import magic as artifact_magic
        from services.artifacts import store as artifact_store
        from services.workspace import store as workspace_store

        workspace = workspace_store.ensure_workspace(db, auth["tenant"], auth["sub"], agent_id, run_id=run_id)
        if tool_name == "workspace_write":
            content = tool_arguments.get("content")
            if not isinstance(content, str):
                raise RuntimeError("workspace_write requires string content")
            payload = (base64.b64decode(content, validate=True)
                       if (tool_arguments.get("encoding") or "utf8") == "base64"
                       else content.encode("utf-8"))
            return workspace_store.write_file(db, workspace, str(tool_arguments.get("path") or ""), payload,
                                              append=bool(tool_arguments.get("append")))
        if tool_name == "workspace_read":
            return workspace_store.read_file(db, workspace, str(tool_arguments.get("path") or ""),
                                             max_bytes=tool_arguments.get("max_bytes"))
        if tool_name == "workspace_list":
            return workspace_store.list_files(db, workspace, str(tool_arguments.get("path") or ""))
        # publish_artifact：内容可以来自工作区文件，也可以是模型直接给出的正文。
        title = str(tool_arguments.get("name") or "").strip()
        relative = str(tool_arguments.get("path") or "").strip()
        inline = tool_arguments.get("content")
        if relative:
            stored = workspace_store.read_file(db, workspace, relative, max_bytes=artifact_store.max_bytes())
            if stored["truncated"]:
                raise RuntimeError("workspace file exceeds the artifact size limit")
            payload = (base64.b64decode(stored["content"]) if stored["encoding"] == "base64"
                       else stored["content"].encode("utf-8"))
            filename = os.path.basename(relative) or f"{title or 'artifact'}.txt"
            media_type = artifact_magic.media_type_for_filename(filename, tool_arguments.get("media_type") or "")
        elif isinstance(inline, str):
            payload = inline.encode("utf-8")
            filename = str(tool_arguments.get("filename") or f"{title or 'artifact'}.md")
            media_type = artifact_magic.media_type_for_filename(filename, tool_arguments.get("media_type") or "")
        else:
            raise RuntimeError("publish_artifact requires either path or content")
        return artifact_store.publish(
            db, auth["tenant"], auth["sub"], name=title, filename=filename, media_type=media_type,
            payload=payload, agent_id=agent_id, workspace_id=str(workspace["id"]), run_id=run_id,
        )

    def builtin_handler(tool_name: str, tool_arguments: dict):
        """内置工具：知识检索、文档版本对比、互联网检索与工作区/交付物。"""
        if tool_name in WEB_TOOL_NAMES:
            from services.web_search.tools import run_tool

            return run_tool(tool_name, tool_arguments)
        if tool_name in WORKSPACE_TOOL_NAMES:
            return _workspace_tool(tool_name, tool_arguments)
        if tool_name == "compare_versions":
            return _compare_versions_tool(db, auth, kb_id, tool_arguments)
        if tool_name != "knowledge_search":
            raise RuntimeError(f"Tool {tool_name} has no builtin implementation")
        if mcp_endpoint:
            if not hmac_secret:
                raise RuntimeError("IPX_INTERNAL_HMAC_SECRET is required when MCP is enabled")
            payload = call_ipx_tool(mcp_endpoint, auth["tenant"], auth["sub"], agent_id, hmac_secret, "knowledge_search", {
                "agent_id": agent_id, "knowledge_base_id": kb_id,
                "query": tool_arguments.get("question") or body.question, "limit": body.limit,
            })
            return {"answer": payload["answer"], "citations": payload["citations"]}
        return knowledge_answer(
            db, auth["tenant"], kb_id, tool_arguments.get("question") or body.question,
            body.limit, auth["sub"], agent_id, memory,
        )

    executor = durable_executor(
        db, auth["tenant"], run_id,
        make_executor(db, auth["tenant"], identity, hmac_secret, run_id, builtin_handler),
    )
    try:
        outcomes = await execute_plan(plan, executor)
    except Exception as error:
        db.execute("UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (RunState.FAILED.value, str(error)[:1000], run_id))
        db.commit()
        raise HTTPException(500, "Agent run failed") from error

    # Persist the plan and its outcomes.
    for index, (step, outcome) in enumerate(zip(plan.steps, outcomes), start=1):
        db.execute(
            "INSERT INTO agent_run_steps(id,tenant_id,run_id,step_index,tool_name,status,arguments_json,result_json,error,created_at,completed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP) "
            "ON CONFLICT(run_id,step_index) DO UPDATE SET status=excluded.status,result_json=excluded.result_json,error=excluded.error,completed_at=CURRENT_TIMESTAMP",
            (str(uuid.uuid4()), auth["tenant"], run_id, index, step.tool, outcome.status,
             json.dumps({k: v for k, v in step.arguments.items() if not k.startswith("__")}, ensure_ascii=False, default=str),
             json.dumps(outcome.result, ensure_ascii=False, default=str) if outcome.result is not None else "{}",
             outcome.error),
        )

    completed = [outcome for outcome in outcomes if outcome.status == "completed"]
    waiting = [outcome for outcome in outcomes if outcome.status == "waiting_approval"]
    failed = [outcome for outcome in outcomes if outcome.status == "failed"]
    final_result = completed[-1].result if completed else None
    answer_text = result_to_answer(final_result) if final_result is not None else ""
    citations = result_to_citations(final_result) if final_result is not None else []

    if failed and not completed:
        db.execute("UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (RunState.FAILED.value, failed[0].error, run_id))
        db.commit()
        raise HTTPException(502, f"Tool execution failed: {failed[0].error}") from None

    approval_id = next((outcome.approval_id for outcome in outcomes if outcome.approval_id), None)
    if waiting and not approval_id:
        # The approval gate refuses to let a run approve itself, and a tenant
        # with a single administrator has no peer. Fail loudly instead of
        # leaving the run parked in waiting_approval with nothing to decide.
        reason = (
            "This tool needs approval from a second administrator; a run cannot approve its own "
            "high-risk action. Add another admin to this tenant and retry."
        )
        db.execute(
            "UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (RunState.FAILED.value, reason, run_id),
        )
        db.commit()
        raise HTTPException(409, reason) from None

    status = RunState.COMPLETED.value
    if waiting:
        # The run pauses on the approval gate instead of failing.
        status = "waiting_approval"
    db.execute("DELETE FROM agent_messages WHERE run_id=? AND role='assistant'", (run_id,))
    db.execute(
        "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,citations_json,sequence_no) "
        "VALUES(?,?,?,?,'assistant',?,?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
        (str(uuid.uuid4()), auth["tenant"], conversation_id, run_id, answer_text or summarize(outcomes),
         json.dumps(citations, ensure_ascii=False, default=str), conversation_id),
    )
    db.execute("UPDATE agent_runs SET status=?,answer=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (status, answer_text, run_id))
    audit(db, auth, "agent.run.completed", "agent_run", run_id,
          {"knowledge_base_id": kb_id, "conversation_id": conversation_id, "steps": len(plan.steps)})
    db.commit()
    if status == RunState.COMPLETED.value:
        try:
            from services.agent_runtime import learning

            if learning.enabled():
                learning.create_candidate_from_run(db, auth["tenant"], run_id, auth["sub"])
        except Exception:  # learning must never fail a completed run
            import logging

            logging.getLogger("ipx.agent").warning("learning candidate creation failed", exc_info=True)
    if approval_id:
        await dispatch_approval(db, auth["tenant"], approval_id, run_id)

    return {
        "run_id": run_id, "conversation_id": conversation_id, "status": status,
        "question": body.question, "answer": answer_text, "citations": citations,
        "plan": plan.to_dict(),
        "steps": [outcome.to_dict() for outcome in outcomes],
        "summary": summarize(outcomes),
        "mode": "orchestrated",
        # Non-null only while the run is paused on the approval gate; callers
        # (Feishu worker, UI) use it to route the decision and to reply later.
        "approval_id": approval_id,
    }


@router.post("/api/knowledge-bases/{kb_id}/agent")
async def run_agent(kb_id: str, body: QueryRequest, auth=Depends(current_user), db=Depends(get_db)):
    return await execute_agent_run(kb_id, body, auth, db)


@router.post("/api/agent/runs", status_code=201)
async def create_agent_run(body: AgentRunRequest, auth=Depends(current_user), db=Depends(get_db)):
    query = QueryRequest(question=body.question, limit=body.limit, conversation_id=body.conversation_id, agent_id=body.agent_id)
    policy = {"allowed_tools": body.allowed_tools, "max_risk_level": body.max_risk_level}
    temporal_address = os.getenv("IPX_TEMPORAL_ADDRESS", "").strip()
    if not temporal_address:
        return await execute_agent_run(body.knowledge_base_id, query, auth, db, tool_policy=policy)
    queued = await execute_agent_run(
        body.knowledge_base_id, query, auth, db, queue_only=True, tool_policy=policy,
    )
    try:
        from temporalio.client import Client
        from services.approval_workflow.agent_workflow import AgentRunWorkflow
        client = await Client.connect(temporal_address)
        await client.start_workflow(
            AgentRunWorkflow.run,
            args=[queued["run_id"], auth["tenant"], auth["sub"], body.knowledge_base_id],
            id=f"ipx-agent-{queued['run_id']}", task_queue=os.getenv("IPX_AGENT_TASK_QUEUE", "ipx-agent-runs"),
        )
    except Exception as error:
        db.execute("UPDATE agent_runs SET status='dispatch_failed',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], queued["run_id"]))
        db.commit()
        raise HTTPException(503, "Agent workflow dispatch failed; run can be resumed by ID") from error
    return queued


@router.post("/api/agent/runs/{run_id}/resume")
async def resume_agent_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute(
        "SELECT knowledge_base_id,question,agent_id,status,allowed_tools,max_risk_level "
        "FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=?",
        (run_id, auth["tenant"], auth["sub"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Agent run not found")
    if row["status"] == "waiting_approval":
        raise HTTPException(409, "Run is awaiting an approval decision")
    return await execute_agent_run(
        row["knowledge_base_id"],
        QueryRequest(question=row["question"], agent_id=row["agent_id"]),
        auth, db, run_id,
        tool_policy={"allowed_tools": row["allowed_tools"] or [], "max_risk_level": row["max_risk_level"]},
    )


@router.get("/api/agent/runs/{run_id}")
def get_agent_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    run = db.execute("SELECT * FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=?", (run_id, auth["tenant"], auth["sub"])).fetchone()
    if not run:
        raise HTTPException(404, "Agent run not found")
    steps = db.execute("SELECT step_index,tool_name,status,arguments_json,result_json,error,created_at,completed_at FROM agent_run_steps WHERE run_id=? ORDER BY step_index", (run_id,)).fetchall()
    return {**dict(run), "steps": [{**dict(step), "arguments": json.loads(step["arguments_json"]), "result": json.loads(step["result_json"])} for step in steps]}


@router.get("/api/agent/runs")
def list_agent_runs(limit: int = Query(default=20, ge=1, le=100),
                    auth=Depends(current_user), db=Depends(get_db)):
    """The signed-in user's recent runs, newest first.

    The workbench shows this as 最近任务；admin views use /api/tool-executions
    and the audit log instead, so this endpoint never widens to the tenant.
    """
    rows = db.execute(
        "SELECT r.id,r.question,r.status,r.created_at,r.updated_at,r.conversation_id,r.agent_id,"
        "r.knowledge_base_id,a.name AS agent_name,k.name AS knowledge_base_name,"
        "(SELECT COUNT(*) FROM agent_run_steps s WHERE s.run_id=r.id) AS step_count "
        "FROM agent_runs r "
        "LEFT JOIN agent_definitions a ON a.id=r.agent_id AND a.tenant_id=r.tenant_id "
        "LEFT JOIN knowledge_bases k ON k.id=r.knowledge_base_id AND k.tenant_id=r.tenant_id "
        "WHERE r.tenant_id=? AND r.user_id=? ORDER BY r.created_at DESC LIMIT ?",
        (auth["tenant"], auth["sub"], limit),
    ).fetchall()
    return [dict(row) for row in rows]


@router.get("/api/agent/conversations")
def list_agent_conversations(limit: int = Query(default=20, ge=1, le=100),
                             auth=Depends(current_user), db=Depends(get_db)):
    """Conversation list for the workbench sidebar, with a last-message preview."""
    rows = db.execute(
        "SELECT c.id,c.title,c.knowledge_base_id,k.name AS knowledge_base_name,c.created_at,c.updated_at,"
        "(SELECT m.content FROM agent_messages m WHERE m.conversation_id=c.id ORDER BY m.sequence_no DESC LIMIT 1) "
        "AS last_message,(SELECT m.role FROM agent_messages m WHERE m.conversation_id=c.id ORDER BY m.sequence_no DESC LIMIT 1) "
        "AS last_role,(SELECT COUNT(*) FROM agent_messages m WHERE m.conversation_id=c.id) AS message_count "
        "FROM agent_conversations c "
        "LEFT JOIN knowledge_bases k ON k.id=c.knowledge_base_id AND k.tenant_id=c.tenant_id "
        "WHERE c.tenant_id=? AND c.user_id=? ORDER BY c.updated_at DESC LIMIT ?",
        (auth["tenant"], auth["sub"], limit),
    ).fetchall()
    return [dict(row) for row in rows]


@router.get("/api/agent/conversations/{conversation_id}")
def get_agent_conversation(conversation_id: str, auth=Depends(current_user), db=Depends(get_db)):
    conversation = db.execute("SELECT id,knowledge_base_id,title,created_at,updated_at FROM agent_conversations WHERE id=? AND tenant_id=? AND user_id=?", (conversation_id, auth["tenant"], auth["sub"])).fetchone()
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    messages = db.execute("SELECT id,run_id,role,content,citations_json,created_at FROM agent_messages WHERE conversation_id=? ORDER BY sequence_no", (conversation_id,)).fetchall()
    return {**dict(conversation), "messages": [{**dict(message), "citations": json.loads(message["citations_json"])} for message in messages]}

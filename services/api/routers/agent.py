"""Agent definitions, tool bindings, tool executions and Agent runs."""
from __future__ import annotations

import base64
import difflib
import json
import os
import uuid
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any, Awaitable, Callable

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query

from services.agent_runtime.approval_gate import is_self_approvable_device_tool, snapshot_digest
from services.agent_runtime.core import RunState, ToolRegistry
from services.agent_runtime.device_tools import call_device_tool, online_device_ids
from services.agent_runtime.durable import (
    canonical_json,
    durable_executor,
    load_checkpoint,
    save_checkpoint,
)
from services.agent_runtime.execution import make_executor, result_to_answer, result_to_citations
from services.agent_runtime.harness import NATIVE_KIND, HarnessUnavailable, adapter_for, resolve_harness
from services.agent_runtime.mcp_client import call_ipx_tool
from services.agent_runtime.mcp_gateway import dispatch_remote_tool
from services.agent_runtime.orchestrator import Plan, PlanStep, STATUS_WAITING_INPUT, execute_plan, summarize
from services.api import document_versions
from services.api.agent_versions import diff_versions, ensure_agent_version, rollback_to_version, run_snapshot
from services.api.database import get_db, is_integrity_error
from services.api.document_acl import visible_document_ids
from services.api.execution_events import append_run_event, ensure_execution_run
from services.api.routers.common import audit, db_datetime, is_admin, owned_kb, require_admin
from services.api.routers.models import (
    AgentCreateRequest,
    AgentQuestionAnswerRequest,
    AgentRunRequest,
    AgentToolBindingRequest,
    AgentUpdateRequest,
    QueryRequest,
    ToolApprovalDecisionRequest,
    ToolReconciliationRequest,
)
from services.api.security import current_user
from services.api.secrets import secret
from services.harness_kernel import HarnessEngine, RunRequest
from services.harness_plugins.agent_native import (
    DIRECT_ANSWER_PROMPT,
    assemble as assemble_native_agent,
    is_plain_greeting,
)
from services.harness_plugins.rag_knowledge import (
    KNOWLEDGE_SEARCH,
    answer as knowledge_rag_answer,
    assemble as assemble_rag,
    is_knowledge_tool,
)
from services.model_gateway.budget import BudgetExceeded, check_budget
from services.model_gateway.client import get_chat_client, profile_client

router = APIRouter()

HARNESS_ENGINE = HarnessEngine()

WEB_TOOL_NAMES = {"web_search", "web_fetch", "web_research"}
WEB_GUIDANCE_TOOL_NAMES = {"web_guidance_search", "web_guidance_retrieve", "web_guidance_verify"}
WORKSPACE_TOOL_NAMES = {"workspace_write", "workspace_read", "workspace_list", "publish_artifact"}

#: Run states in which a tool call may still be in flight. Reconciling one of
#: those rows would race a live executor, so the endpoint refuses them.
ACTIVE_RUN_STATUSES = {"queued", "running", "waiting_approval", "waiting_input", "in_progress"}


@router.get("/api/agent/tools")
def list_builtin_agent_tools(auth=Depends(current_user)):
    registry = ToolRegistry()
    registry.register(
        KNOWLEDGE_SEARCH, "Search authorized documents in the selected knowledge base", lambda **_: None,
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
        "ask_user", "Ask the user a clarifying question and pause the run until they answer",
        lambda **_: None,
        {"type": "object", "properties": {"question": {"type": "string", "minLength": 2, "maxLength": 500},
                                          "options": {"type": "array",
                                                      "items": {"type": "string", "minLength": 1, "maxLength": 120},
                                                      "minItems": 2, "maxItems": 4}},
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


@router.get("/api/agents/{agent_id}/config")
def get_agent_config(agent_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Current mutable configuration plus the latest immutable version."""
    row = db.execute(
        "SELECT a.id,a.name,a.description,a.max_steps,a.status,a.harness_id,a.model_profile_id,"
        "a.system_prompt,h.name AS harness_name,p.name AS model_profile_name "
        "FROM agent_definitions a "
        "LEFT JOIN harnesses h ON h.id=a.harness_id AND h.tenant_id=a.tenant_id "
        "LEFT JOIN model_profiles p ON p.id=a.model_profile_id AND p.tenant_id=a.tenant_id "
        "WHERE a.id=? AND a.tenant_id=?",
        (agent_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Agent not found")
    latest = db.execute(
        "SELECT id,version,created_at FROM agent_versions "
        "WHERE tenant_id=? AND agent_id=? ORDER BY version DESC LIMIT 1",
        (auth["tenant"], agent_id),
    ).fetchone()
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "max_steps": int(row["max_steps"]),
        "status": row["status"],
        "harness_id": row["harness_id"],
        "harness_name": row["harness_name"],
        "model_profile_id": row["model_profile_id"],
        "model_profile_name": row["model_profile_name"],
        "system_prompt": row["system_prompt"],
        "agent_version_id": latest["id"] if latest else None,
        "agent_version": int(latest["version"]) if latest else 0,
        "version_created_at": latest["created_at"] if latest else None,
    }


@router.get("/api/agents/{agent_id}/versions")
def list_agent_versions(agent_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Immutable configuration snapshots, newest first."""
    agent = db.execute(
        "SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?",
        (agent_id, auth["tenant"]),
    ).fetchone()
    if not agent:
        raise HTTPException(404, "Agent not found")
    rows = db.execute(
        "SELECT id,version,name,description,system_prompt,harness_id,model_profile_id,"
        "tool_ids_json,policy_json,created_at FROM agent_versions "
        "WHERE tenant_id=? AND agent_id=? ORDER BY version DESC",
        (auth["tenant"], agent_id),
    ).fetchall()
    def _decode(value, fallback):
        if value in (None, ""):
            return fallback
        return json.loads(value) if isinstance(value, str) else value

    return [
        {
            "id": row["id"],
            "version": int(row["version"]),
            "name": row["name"],
            "description": row["description"],
            "system_prompt": row["system_prompt"],
            "harness_id": row["harness_id"],
            "model_profile_id": row["model_profile_id"],
            "tool_ids": _decode(row["tool_ids_json"], []),
            "policy": _decode(row["policy_json"], {}),
            "created_at": row["created_at"],
        }
        for row in rows
    ]


@router.post("/api/agents/{agent_id}/versions/{version_id}/release", status_code=201)
def release_agent_version(
    agent_id: str,
    version_id: str,
    environment: str = Body(default="production"),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Promote an immutable snapshot to an environment; supersedes the active one."""
    require_admin(db, auth)
    if environment not in ("dev", "staging", "production"):
        raise HTTPException(422, "environment must be dev, staging or production")
    version = db.execute(
        "SELECT id,version FROM agent_versions WHERE tenant_id=? AND agent_id=? AND id=?",
        (auth["tenant"], agent_id, version_id),
    ).fetchone()
    if not version:
        raise HTTPException(404, "Agent version not found")
    db.execute(
        "UPDATE agent_version_releases SET release_status='superseded' "
        "WHERE tenant_id=? AND agent_id=? AND environment=? AND release_status='promoted'",
        (auth["tenant"], agent_id, environment),
    )
    release_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_version_releases"
        "(id,tenant_id,agent_id,agent_version_id,environment,release_status,released_by) "
        "VALUES(?,?,?,?,?,'promoted',?)",
        (release_id, auth["tenant"], agent_id, version_id, environment, auth["sub"]),
    )
    audit(db, auth, "agent_version.release", "agent_version", version_id, {"environment": environment})
    db.commit()
    return {
        "id": release_id, "agent_id": agent_id, "agent_version_id": version_id,
        "version": int(version["version"]), "environment": environment, "release_status": "promoted",
    }


@router.get("/api/agents/{agent_id}/versions/{version_a}/diff/{version_b}")
def diff_agent_versions(
    agent_id: str, version_a: str, version_b: str, auth=Depends(current_user), db=Depends(get_db)
):
    """Field-by-field diff between two immutable snapshots."""
    agent = db.execute(
        "SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?", (agent_id, auth["tenant"])
    ).fetchone()
    if not agent:
        raise HTTPException(404, "Agent not found")
    diff = diff_versions(db, auth["tenant"], agent_id, version_a, version_b)
    if diff is None:
        raise HTTPException(404, "One or both versions not found")
    return diff


@router.post("/api/agents/{agent_id}/versions/{version_id}/rollback", status_code=201)
def rollback_agent_version(
    agent_id: str, version_id: str, auth=Depends(current_user), db=Depends(get_db)
):
    """Restore the mutable definition to a historical snapshot; mints a new version."""
    require_admin(db, auth)
    version = db.execute(
        "SELECT id FROM agent_versions WHERE tenant_id=? AND agent_id=? AND id=?",
        (auth["tenant"], agent_id, version_id),
    ).fetchone()
    if not version:
        raise HTTPException(404, "Agent version not found")
    result = rollback_to_version(db, auth["tenant"], agent_id, version_id, auth["sub"])
    if result is None:
        raise HTTPException(404, "Agent not found")
    audit(db, auth, "agent_version.rollback", "agent_version", version_id, {"new_version": result["version"]})
    db.commit()
    return {
        "agent_id": agent_id,
        "restored_from_version_id": version_id,
        "new_version": result["version"],
        "new_version_id": result["id"],
    }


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
        default = db.execute("SELECT id FROM tool_definitions WHERE tenant_id=? AND name=? AND enabled=TRUE ORDER BY version DESC LIMIT 1", (auth["tenant"], KNOWLEDGE_SEARCH)).fetchone()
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
        version = ensure_agent_version(db, auth["tenant"], agent_id, auth["sub"])
        audit(db, auth, "agent.create", "agent", agent_id, {"name": body.name, "version": version["version"] if version else 0})
        db.commit()
    except Exception as error:
        db.rollback()
        raise HTTPException(409, "Agent name already exists") from error
    return {
        "id": agent_id, "name": body.name, "status": "active",
        "tools": list(set(tool_ids)),
        "agent_version_id": version["id"] if version else None,
        "version": version["version"] if version else 0,
    }


@router.patch("/api/agents/{agent_id}")
def update_agent(
    agent_id: str,
    body: AgentUpdateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Update the definition; a changed config produces a new immutable version."""
    require_admin(db, auth)
    agent = db.execute(
        "SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?",
        (agent_id, auth["tenant"]),
    ).fetchone()
    if not agent:
        raise HTTPException(404, "Agent not found")

    provided = body.model_dump(exclude_unset=True)
    if provided.get("harness_id"):
        harness = db.execute(
            "SELECT id FROM harnesses WHERE id=? AND tenant_id=?",
            (provided["harness_id"], auth["tenant"]),
        ).fetchone()
        if not harness:
            raise HTTPException(404, "Harness not found")
    if provided.get("model_profile_id"):
        profile = db.execute(
            "SELECT id FROM model_profiles WHERE id=? AND tenant_id=?",
            (provided["model_profile_id"], auth["tenant"]),
        ).fetchone()
        if not profile:
            raise HTTPException(404, "Model profile not found")

    assignments = []
    values: list[object] = []
    for field in ("name", "description", "max_steps", "harness_id", "model_profile_id", "system_prompt"):
        if field not in provided:
            continue
        value = provided[field]
        if value is None:
            if field in {"name", "max_steps"}:
                continue
            value = "" if field in {"system_prompt", "description"} else None
        elif field == "name":
            value = str(value).strip()
        assignments.append(f"{field}=?")
        values.append(value)

    try:
        if assignments:
            values.extend([agent_id, auth["tenant"]])
            db.execute(
                "UPDATE agent_definitions SET " + ", ".join(assignments)
                + " WHERE id=? AND tenant_id=?",
                tuple(values),
            )
        version = ensure_agent_version(db, auth["tenant"], agent_id, auth["sub"])
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Agent name already exists") from None
        raise
    audit(db, auth, "agent.update", "agent", agent_id, {
        "fields": sorted(provided),
        "version": version["version"] if version else 0,
    })
    db.commit()
    return {
        "id": agent_id,
        "agent_version_id": version["id"] if version else None,
        "version": version["version"] if version else 0,
        "config": version["definition"] if version else None,
    }


@router.put("/api/agents/{agent_id}/tools/{tool_id}")
def bind_agent_tool(agent_id: str, tool_id: str, body: AgentToolBindingRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    agent = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?", (agent_id, auth["tenant"])).fetchone()
    tool = db.execute("SELECT id FROM tool_definitions WHERE id=? AND tenant_id=? AND enabled=TRUE", (tool_id, auth["tenant"])).fetchone()
    if not agent or not tool:
        raise HTTPException(404, "Agent or tool not found")
    db.execute("INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) VALUES(?,?,?,?,?,?) ON CONFLICT(agent_id,tool_id) DO UPDATE SET enabled=excluded.enabled,requires_approval=excluded.requires_approval", (str(uuid.uuid4()), auth["tenant"], agent_id, tool_id, body.enabled, body.requires_approval))
    version = ensure_agent_version(db, auth["tenant"], agent_id, auth["sub"])
    audit(db, auth, "agent.tool.bind", "agent", agent_id, {"tool_id": tool_id, "enabled": body.enabled, "requires_approval": body.requires_approval, "version": version["version"] if version else 0})
    db.commit()
    return {
        "agent_id": agent_id, "tool_id": tool_id,
        "enabled": body.enabled, "requires_approval": body.requires_approval,
        "agent_version_id": version["id"] if version else None,
        "version": version["version"] if version else 0,
    }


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


_APPROVAL_SELECT = (
    "SELECT a.id,a.execution_id,e.run_id,e.agent_id,a.requested_by,a.resolved_by,a.approver_user_id,"
    "a.status,a.reason,a.expires_at,a.created_at,a.resolved_at,e.tool_name,e.arguments_json,"
    "e.status AS execution_status,e.result_json AS execution_result_json,e.error AS execution_error,"
    "e.completed_at AS execution_completed_at,t.risk_level,t.transport,ru.email AS requested_email,"
    "au.email AS resolved_email,pu.email AS approver_email,"
    "CASE WHEN o.approval_id IS NULL THEN FALSE ELSE TRUE END AS feishu_origin,"
    "o.notified_at AS feishu_notified_at "
    "FROM tool_approvals a "
    "JOIN tool_executions e ON e.id=a.execution_id "
    "LEFT JOIN tool_definitions t ON t.id=e.tool_id "
    "LEFT JOIN users ru ON ru.id=a.requested_by "
    "LEFT JOIN users au ON au.id=a.resolved_by "
    "LEFT JOIN users pu ON pu.id=a.approver_user_id "
    "LEFT JOIN feishu_approval_origins o ON o.approval_id=a.id AND o.tenant_id=a.tenant_id "
)


def _approval_payload(row) -> dict:
    item = {
        **dict(row),
        "arguments": json.loads(row["arguments_json"]),
        "execution_result": json.loads(row["execution_result_json"] or "{}"),
        "feishu_origin": bool(row["feishu_origin"]),
    }
    item.pop("execution_result_json", None)
    return item


_WORKSPACE_DIFF_LIMIT = 200_000


def _workspace_write_diff(
    path: str, old_text: str, new_text: str, *, append: bool = False, created: bool = False
) -> dict:
    """Unified diff for a ``workspace_write`` approval, capped for a phone screen."""
    if append:
        new_text = old_text + new_text
    truncated = len(new_text) > _WORKSPACE_DIFF_LIMIT
    if truncated:
        new_text = new_text[:_WORKSPACE_DIFF_LIMIT]
    diff_lines = list(
        difflib.unified_diff(
            old_text.splitlines(),
            new_text.splitlines(),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
            lineterm="",
        )
    )
    diff_text = "\n".join(diff_lines)
    if len(diff_text) > _WORKSPACE_DIFF_LIMIT:
        diff_text = diff_text[:_WORKSPACE_DIFF_LIMIT]
        truncated = True
    return {
        "path": path,
        "diff": diff_text,
        "added": sum(1 for line in diff_lines if line.startswith("+") and not line.startswith("+++")),
        "removed": sum(1 for line in diff_lines if line.startswith("-") and not line.startswith("---")),
        "created": created,
        "truncated": truncated,
        "binary": False,
    }


@router.get("/api/tool-approvals/{approval_id}/diff")
def get_tool_approval_diff(approval_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Text diff for a pending workspace write, read from the run's workspace.

    Only the text case is supported. Binary or oversized files return a flag
    instead of a misleading diff; the approval sheet falls back to raw arguments.
    """
    require_admin(db, auth)
    row = db.execute(
        "SELECT a.id,a.tenant_id,e.run_id,e.agent_id,e.tool_name,e.arguments_json,r.user_id "
        "FROM tool_approvals a "
        "JOIN tool_executions e ON e.id=a.execution_id "
        "JOIN agent_runs r ON r.id=e.run_id "
        "WHERE a.id=? AND a.tenant_id=?",
        (approval_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Approval request not found")
    if row["tool_name"] != "workspace_write":
        raise HTTPException(400, "Diff preview is only available for workspace writes")

    arguments = json.loads(row["arguments_json"] or "{}")
    path = str(arguments.get("path") or "").strip()
    content = arguments.get("content")
    if not path or not isinstance(content, str):
        raise HTTPException(400, "Workspace write arguments are incomplete")

    binary = False
    if (arguments.get("encoding") or "utf8") != "utf8":
        try:
            content = base64.b64decode(content, validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            binary = True

    old_text = ""
    created = True
    old_truncated = False
    if not binary:
        from services.workspace import store as workspace_store

        workspace = db.execute(
            "SELECT * FROM agent_workspaces WHERE tenant_id=? "
            "AND agent_id IS NOT DISTINCT FROM ?::uuid "
            "AND owner_user_id IS NOT DISTINCT FROM ?::uuid AND status='active' "
            "ORDER BY created_at DESC LIMIT 1",
            (row["tenant_id"], row["agent_id"], row["user_id"]),
        ).fetchone()
        if workspace:
            try:
                stored = workspace_store.read_file(db, workspace, path, max_bytes=_WORKSPACE_DIFF_LIMIT)
                if stored.get("encoding") != "utf8":
                    binary = True
                else:
                    old_text = stored.get("content") or ""
                    created = False
                    old_truncated = bool(stored.get("truncated"))
            except workspace_store.WorkspaceNotFound:
                created = True
            except workspace_store.WorkspaceError as error:
                raise HTTPException(400, str(error)) from error

    if binary:
        return {
            "path": path,
            "diff": "",
            "added": 0,
            "removed": 0,
            "created": created,
            "truncated": False,
            "binary": True,
        }
    result = _workspace_write_diff(
        path, old_text, content, append=bool(arguments.get("append")), created=created
    )
    result["truncated"] = bool(result["truncated"] or old_truncated)
    return result


@router.get("/api/tool-approvals")
def list_tool_approvals(auth=Depends(current_user), db=Depends(get_db)):
    """Approval inbox with requester/approver, execution and Feishu delivery state."""
    require_admin(db, auth)
    rows = db.execute(
        _APPROVAL_SELECT + "WHERE a.tenant_id=? ORDER BY a.created_at DESC LIMIT 500",
        (auth["tenant"],),
    ).fetchall()
    return [_approval_payload(row) for row in rows]


@router.get("/api/tool-approvals/{approval_id}")
def get_tool_approval(approval_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Single approval for the mobile detail screen; no full inbox scan."""
    require_admin(db, auth)
    row = db.execute(
        _APPROVAL_SELECT + "WHERE a.tenant_id=? AND a.id=?",
        (auth["tenant"], approval_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Approval request not found")
    return _approval_payload(row)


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
    # 受控命令执行是“同一个人在手机上确认自己电脑上的操作”的产品路径，允许
    # 发起人自行批准；其余高风险工具仍要求另一名管理员，保持职责分离。
    is_device_command = is_self_approvable_device_tool(
        approval["tool_name"], approval["transport"]
    )
    if str(approval["requested_by"]) == str(auth["sub"]) and not is_device_command:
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
                ApprovalWorkflow.decide, args=[body.decision.upper(), approval["arguments_sha256"], auth["sub"], body.reason]
            )
        except Exception as error:
            raise HTTPException(503, "Approval workflow is unavailable; no tool was executed") from error
        audit(db, auth, "tool.approval.signaled", "tool_execution", approval["execution_id"], {"approval_id": approval_id, "decision": body.decision, "reason": body.reason})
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
        elif approval["transport"] == "device":
            # 审批只决定"允许执行"；真正跑在用户机器上的仍是设备自己。
            result = call_device_tool(
                auth["tenant"], approval["tool_name"], arguments,
                run_id=approval["execution_id"],
            )
        elif approval["tool_name"] == KNOWLEDGE_SEARCH:
            owned_kb(db, auth["tenant"], arguments["knowledge_base_id"])
            result = knowledge_rag_answer(
                db, auth["tenant"], arguments["knowledge_base_id"], arguments["query"],
                int(arguments.get("limit", 5)), auth["sub"], str(approval["agent_id"]),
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


def _question_for_step(db, tenant_id: str, run_id: str, step_id: str):
    return db.execute(
        "SELECT id,question,options_json,status,answer FROM agent_run_questions "
        "WHERE tenant_id=? AND run_id=? AND step_id=? ORDER BY created_at DESC LIMIT 1",
        (tenant_id, run_id, step_id),
    ).fetchone()


def _open_question(
    db, tenant_id: str, run_id: str, step_id: str, arguments: dict,
) -> tuple[str, str, list[str], bool]:
    """Record the question a paused step is waiting for.

    Returns ``(question_id, question, options, created)``. The unique key on
    ``(tenant_id, run_id, step_id)`` makes a replayed plan reuse the same row
    instead of asking twice.
    """
    question = str(arguments.get("question") or "").strip()[:500]
    raw_options = arguments.get("options")
    options: list[str] = []
    if isinstance(raw_options, list):
        options = [str(item).strip()[:120] for item in raw_options if str(item).strip()][:4]
    question_id = str(uuid.uuid4())
    inserted = db.execute(
        "INSERT INTO agent_run_questions(id,tenant_id,run_id,step_id,question,options_json,status) "
        "VALUES(?,?,?,?,?,?,'pending') ON CONFLICT (tenant_id,run_id,step_id) DO NOTHING",
        (question_id, tenant_id, run_id, step_id, question, json.dumps(options, ensure_ascii=False)),
    ).rowcount
    db.commit()
    row = _question_for_step(db, tenant_id, run_id, step_id)
    if row is None:
        # The insert lost a race and the winner has not committed yet.
        return question_id, question, options, False
    return str(row["id"]), str(row["question"]), json.loads(row["options_json"] or "[]"), bool(inserted)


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


def _available_device_tools(db, tenant_id: str, tools: list[dict]) -> list[dict]:
    """只暴露当前真的能跑的设备工具：设备在线且该设备已授权对应能力。"""
    device_tools = [tool for tool in tools if tool.get("transport") == "device"]
    if not device_tools:
        return tools
    online = online_device_ids(tenant_id) or set()
    if not online:
        return [tool for tool in tools if tool.get("transport") != "device"]
    rows = db.execute(
        "SELECT device_id,tool_name FROM device_capabilities WHERE tenant_id=? AND granted=TRUE",
        (tenant_id,),
    ).fetchall()
    available = {
        str(row["tool_name"]) for row in rows if str(row["device_id"]) in online
    }
    return [
        tool for tool in tools
        if tool.get("transport") != "device" or tool.get("name") in available
    ]


def resolve_run_model(
    db,
    tenant_id: str,
    requested: str | None,
    harness_config,
) -> str | None:
    """Which Model Profile answers this run.

    Priority: the profile the request asks for > the Agent's own binding > the
    Harness default (both already merged by ``resolve_harness``) > the platform
    default model. A profile of another tenant is rejected instead of ignored,
    so a wrong id never silently answers with a different model.
    """
    explicit = str(requested or "").strip()
    candidate = explicit or str(getattr(harness_config, "model_profile_id", "") or "").strip()
    if not candidate:
        return None
    try:
        row = db.execute(
            "SELECT p.enabled AS enabled FROM model_profiles p "
            "JOIN model_providers v ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
            "WHERE p.id=? AND p.tenant_id=?",
            (candidate, tenant_id),
        ).fetchone()
    except Exception:  # noqa: BLE001 - 模型目录不可用时退回平台默认模型
        return None
    if not row:
        if explicit:
            raise HTTPException(404, "Model profile not found")
        return None
    if not row["enabled"]:
        if explicit:
            raise HTTPException(400, "该模型已停用，无法用于本次对话")
        # 绑定指向一个停用的模型时退回平台默认模型，而不是让整个运行失败。
        return None
    return candidate


def stored_model_profile(row) -> str | None:
    """The Model Profile a stored run was created with."""
    try:
        raw = row["definition_snapshot"]
    except (IndexError, KeyError):
        return None
    if not raw:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    value = str(raw.get("run_model_profile_id") or "").strip()
    return value or None


async def verify_answer_guidance(final_text: str, *, bundle, emit) -> None:
    """对回答中的 fenced code blocks 做一次静态检查。

    只在本次 run 触发过指南检索时执行；任何异常都只写一个 ``guidance.error``
    事件，不改变回答、状态或 HTTP 结果。
    """
    try:
        trace = getattr(bundle, "trace", None) or {}
        guidance = trace.get("guidance") or {}
        if not isinstance(guidance, dict) or guidance.get("triggered") is not True:
            return

        from services.guidance import checks

        blocks = checks.fenced_code_blocks(final_text or "")
        if not blocks:
            return
        report = checks.verify(
            blocks,
            environment="web",
            release_id=str(guidance.get("release_id") or trace.get("release_id") or ""),
        )
        if not report.findings:
            return

        findings = []
        for finding in report.findings[:100]:
            data = asdict(finding)
            data["excerpt"] = str(data.get("excerpt") or "")[:200]
            findings.append(data)
        await emit({
            "type": "guidance.verify",
            "release_id": report.release_id,
            "scanned": dict(report.scanned),
            "summary": dict(report.summary),
            "findings": findings,
        })
    except Exception as error:  # noqa: BLE001 - 检查失败不得影响 run
        try:
            await emit({
                "type": "guidance.error",
                "stage": "verify",
                "error_type": type(error).__name__,
            })
        except Exception:  # noqa: BLE001 - 连事件都写不进去时只能放弃
            pass


async def execute_agent_run(
    kb_id: str | None,
    body: QueryRequest,
    auth,
    db,
    existing_run_id: str | None = None,
    queue_only: bool = False,
    tool_policy: dict | None = None,
    parent_run_id: str | None = None,
    delegation_depth: int = 0,
    sandbox_profile: str = "standard",
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
):
    """Run one Agent turn.

    ``on_event`` turns the run into a stream of progress events. The blocking
    callers leave it unset and keep the exact same behaviour; the SSE endpoint
    passes a sink and renders the run as it happens instead of waiting for the
    whole answer.

    Events are persisted to ``run_events`` before they reach ``on_event``, so
    a dropped stream never drops the execution record.
    """
    run_id = existing_run_id or str(uuid.uuid4())
    requested_mode = str(getattr(body, "permission_mode", "default") or "default").strip().lower()
    if requested_mode not in {"default", "auto", "read_only"}:
        raise HTTPException(422, "Unknown permission mode")
    mode = requested_mode
    # 请求显式指定的模型：恢复旧 Run 时以旧 Run 记录的模型为准。
    requested_model_profile_id = str(getattr(body, "model_profile_id", "") or "").strip() or None

    async def emit(event: dict[str, Any]) -> None:
        append_run_event(
            auth["tenant"], run_id, event,
            created_by=auth["sub"], permission_mode=mode,
        )
        if on_event is not None:
            await on_event(event)

    if kb_id:
        owned_kb(db, auth["tenant"], kb_id)
    existing = None
    if existing_run_id:
        existing = db.execute(
            "SELECT * FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=? "
            "AND knowledge_base_id IS NOT DISTINCT FROM ?",
            (existing_run_id, auth["tenant"], auth["sub"], kb_id),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Agent run not found")
        if existing["status"] == RunState.COMPLETED.value:
            await emit({"type": "done", "run_id": existing_run_id, "status": existing["status"], "reused": True})
            return {"run_id": existing_run_id, "status": existing["status"], "answer": existing["answer"], "reused": True}
        if existing["status"] == "waiting_approval":
            raise HTTPException(409, "Run is awaiting an approval decision")
        if existing["status"] == "waiting_input":
            raise HTTPException(409, "Run is awaiting an answer")
        # 恢复旧 Run 沿用已存的权限模式，和 sandbox_profile 一样不可被请求提权。
        mode = str(existing["permission_mode"] or "default").strip().lower()
        requested_model_profile_id = stored_model_profile(existing) or requested_model_profile_id
        body = QueryRequest(
            question=existing["question"], conversation_id=existing["conversation_id"],
            agent_id=existing["agent_id"], permission_mode=mode,
            model_profile_id=requested_model_profile_id,
        )
    if body.agent_id:
        agent_row = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'", (body.agent_id, auth["tenant"])).fetchone()
    else:
        agent_row = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant' AND status='active'", (auth["tenant"],)).fetchone()
    if not agent_row:
        raise HTTPException(404, "Agent not found")
    agent_id = str(agent_row["id"])

    # Resolve the Harness before a Run exists (and on resume). An unavailable
    # adapter must fail with a clear 400 instead of creating a Run that can
    # never execute.
    harness_config = None
    harness_adapter = adapter_for("native")
    try:
        harness_config = resolve_harness(db, auth["tenant"], agent_id)
        harness_adapter = harness_config.adapter
    except HarnessUnavailable as error:
        raise HTTPException(400, str(error)) from None
    external_harness = bool(harness_config and harness_config.kind != NATIVE_KIND)
    if external_harness and not kb_id:
        # 外部 Harness 的运行上下文按知识库组织，没有知识库时无法可靠传递。
        raise HTTPException(400, "外部 Harness 需要绑定知识库，请先选择知识库后重试")
    if external_harness and mode == "read_only":
        # 平台无法为第三方进程提供只读沙箱，给出明确拒绝而不是虚假保证。
        raise HTTPException(400, "只读模式无法约束外部 Harness，请切换到 default 或 auto 后重试。")

    # 生效模型：请求指定的 Profile > Agent 绑定 > Harness 默认 > 平台默认模型。
    # 解析出的 Profile 决定本次运行真正调用的模型，并写进 Run 快照与事件。
    model_profile_id = resolve_run_model(db, auth["tenant"], requested_model_profile_id, harness_config)
    chat_client = (profile_client(db, auth["tenant"], model_profile_id) if model_profile_id else None) or get_chat_client()
    # RAG 以插件形式装配：没有知识库时不装配，其工具也就不会出现在规划器里。
    rag = assemble_rag(
        db, auth["tenant"], kb_id,
        user_id=auth["sub"], agent_id=agent_id, run_id=run_id, client=chat_client,
    )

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
    # 子 run 的禁止清单必须独立保存：只读模式会用 normalize_policy 重建字典。
    disallowed_tools = policy.get("disallowed_tools") or ()
    if mode == "read_only":
        # 只读模式只收紧权限：低风险上限 + 排除需审批工具，不触碰租户边界。
        policy = normalize_policy(policy["allowed_tools"], "LOW", True)
    bound_tools = filter_tools(
        load_bound_tools(db, auth["tenant"], agent_id),
        policy["allowed_tools"], policy["max_risk_level"], policy["exclude_approval_required"],
        disallowed_tools,
    )
    # 互联网工具常驻注册，但未启用时不让规划器看见：否则模型会规划出必然
    # 失败的一步，用户只看到「工具报错」而不是「功能未开启」。
    from services.web_search.config import web_search_enabled

    if not web_search_enabled():
        bound_tools = [tool for tool in bound_tools if tool.get("name") not in WEB_TOOL_NAMES]
    # 设备工具只有在“在线且已授权该能力”时才让规划器看见。否则模型会规划出
    # 必然 404 的一步；命令执行尤其不能在没有设备时被选中。
    bound_tools = _available_device_tools(db, auth["tenant"], bound_tools)
    if rag is None:
        # 未装配 RAG 插件时不把知识类工具交给规划器：否则会规划出必然失败的一步。
        bound_tools = [
            tool for tool in bound_tools if not is_knowledge_tool(tool.get("name"))
        ]
    if not bound_tools and not external_harness:
        raise HTTPException(403, "No tool is allowed by this run policy")
    conversation_id = body.conversation_id or str(uuid.uuid4())
    if body.conversation_id:
        if kb_id:
            conversation = db.execute(
                "SELECT id FROM agent_conversations WHERE id=? AND tenant_id=? AND user_id=? AND knowledge_base_id=?",
                (conversation_id, auth["tenant"], auth["sub"], kb_id),
            ).fetchone()
        else:
            conversation = db.execute(
                "SELECT id FROM agent_conversations WHERE id=? AND tenant_id=? AND user_id=? AND knowledge_base_id IS NULL",
                (conversation_id, auth["tenant"], auth["sub"]),
            ).fetchone()
        if not conversation:
            raise HTTPException(404, "Conversation not found")
    else:
        db.execute(
            "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) VALUES(?,?,?,?,?)",
            (conversation_id, auth["tenant"], auth["sub"], kb_id or None, body.question[:120]),
        )
    project_id = str(getattr(body, "project_id", "") or "").strip() or None
    if project_id:
        project = db.execute(
            "SELECT id FROM projects WHERE id=? AND tenant_id=?",
            (project_id, auth["tenant"]),
        ).fetchone()
        if not project:
            raise HTTPException(404, "Project not found")
    task_id = str(getattr(body, "task_id", "") or "").strip() or None
    if task_id:
        task = db.execute(
            "SELECT id, project_id FROM tasks WHERE id=? AND tenant_id=?",
            (task_id, auth["tenant"]),
        ).fetchone()
        if not task:
            raise HTTPException(404, "Task not found")
        if project_id and str(task["project_id"]) != project_id:
            raise HTTPException(422, "Task belongs to a different project")
    run_status = "queued" if queue_only else "running"
    snapshot = None if existing else run_snapshot(db, auth["tenant"], agent_id, auth["sub"])
    if snapshot is not None:
        # 记录本次运行真正使用的模型：Agent 版本快照里的绑定是配置事实，
        # 这里记录的是这次请求实际生效的模型。
        snapshot["definition_snapshot"] = {
            **snapshot["definition_snapshot"],
            "run_model_profile_id": model_profile_id,
            "run_model": getattr(chat_client, "model", None),
        }
    if not existing:
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,conversation_id,"
            "question,status,allowed_tools,max_risk_level,parent_run_id,delegation_depth,sandbox_profile,"
            "project_id,agent_version_id,definition_snapshot,permission_mode) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id, auth["tenant"], auth["sub"], agent_id, kb_id, conversation_id,
                body.question, run_status,
                policy["allowed_tools"], policy["max_risk_level"],
                parent_run_id, depth, profile, project_id,
                snapshot["agent_version_id"] if snapshot else None,
                json.dumps(snapshot["definition_snapshot"], ensure_ascii=False, default=str) if snapshot else "{}",
                mode,
            ),
        )
        db.execute(
            "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,sequence_no) "
            "VALUES(?,?,?,?,'user',?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
            (str(uuid.uuid4()), auth["tenant"], conversation_id, run_id, body.question, conversation_id),
        )
    else:
        db.execute(
            "UPDATE agent_runs SET status='running',error='',project_id=COALESCE(project_id,?),updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (project_id, run_id),
        )
    if project_id:
        db.execute(
            "UPDATE agent_conversations SET project_id=COALESCE(project_id,?) WHERE id=?",
            (project_id, conversation_id),
        )
    ensure_execution_run(
        db, auth["tenant"], run_id,
        status=run_status, created_by=auth["sub"], project_id=project_id,
        task_id=task_id, permission_mode=mode,
    )
    db.execute("UPDATE agent_conversations SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (conversation_id,))
    db.commit()
    await emit({
        "type": "run",
        "run_id": run_id,
        "conversation_id": conversation_id,
        "agent_id": agent_id,
        "knowledge_base_id": kb_id,
        "status": run_status,
        "permission_mode": mode,
        "harness_id": harness_config.harness_id if harness_config else None,
        "harness_kind": harness_config.kind if harness_config else "native",
        "model_profile_id": model_profile_id,
        "model": getattr(chat_client, "model", None),
    })
    from services.agent_runtime.memory import remember_from_question
    from services.context_engine.bundle import build_context

    # 本次 run 已落库的显式记忆数：收尾的 LLM 提取与它重复时会跳过。
    explicit_memories = remember_from_question(
        db, auth["tenant"], auth["sub"], agent_id, conversation_id, run_id, body.question,
    )
    # 规划阶段就要看到规范、偏好与事实：否则规划器会规划出违反企业规范的步骤，
    # 而用户只能从最终答案里发现「模型不知道我们的约定」。
    bundle = build_context(db, auth["tenant"], body.question, auth["sub"], agent_id)
    # 指南检索的可解释信息写入 run_events；事件只带元数据，不带指南正文。
    guidance_trace = bundle.trace.get("guidance")
    if guidance_trace:
        guidance_fields = {
            key: guidance_trace[key]
            for key in (
                "triggered", "score", "reasons", "technologies", "environment",
                "release_id", "slugs", "scores", "chars", "truncated", "reason",
            )
            if key in guidance_trace
        }
        await emit({"type": "guidance.trigger", **guidance_fields})
        if "slugs" in guidance_trace or guidance_trace.get("reason") in {"no_match", "no_release"}:
            await emit({"type": "guidance.search", **guidance_fields})
    planner_context = bundle.prompt_text()
    if queue_only:
        await emit({"type": "done", "run_id": run_id, "conversation_id": conversation_id, "status": "queued"})
        return {"run_id": run_id, "conversation_id": conversation_id, "status": "queued"}
    if external_harness:
        return await _execute_external_run(
            db=db, auth=auth, run_id=run_id, kb_id=kb_id,
            conversation_id=conversation_id, agent_id=agent_id,
            question=body.question, mode=mode, harness=harness_config, emit=emit,
        )
    checkpoint = load_checkpoint(db, auth["tenant"], run_id, "planner:0")
    planner = None
    existing_plan = None
    max_steps = agent_max_steps(db, agent_id)
    if checkpoint:
        body = QueryRequest(question=body.question, conversation_id=conversation_id, agent_id=agent_id, limit=int(checkpoint.get("limit", 5)), model_profile_id=model_profile_id)
        existing_plan = Plan(steps=[PlanStep(**item) for item in checkpoint["steps"]], question=checkpoint["question"])
    else:
        planner = harness_adapter.planner(
            db, auth["tenant"], bound_tools,
            max_steps=max_steps, run_id=run_id, client=chat_client,
        )

    def run_is_cancelled() -> bool:
        row = db.execute(
            "SELECT status FROM agent_runs WHERE id=? AND tenant_id=?",
            (run_id, auth["tenant"]),
        ).fetchone()
        return bool(row and row["status"] == "cancelled")

    # 原生 Agent 以插件形式装配：规划、ask_user 归一化与上下文注入都归它，
    # 门面只保留 DB、checkpoint、执行与响应。
    native = assemble_native_agent(
        question=body.question,
        tools=bound_tools,
        planner=planner,
        existing_plan=existing_plan,
        context=planner_context,
    )
    bindings = native.bindings()
    bindings.emit = emit
    bindings.should_cancel = run_is_cancelled
    agent_config: dict[str, Any] = {"max_steps": max_steps}
    if model_profile_id:
        agent_config["model_profile_id"] = model_profile_id
    plugin_config: dict[str, dict[str, Any]] = {"ipx.agent.native": agent_config}
    if rag is not None:
        plugin_config["ipx.rag.knowledge"] = {"knowledge_base_id": rag.kb_id}
    plan_result = native.plan(RunRequest(
        tenant_id=auth["tenant"],
        user_id=auth["sub"],
        question=body.question,
        conversation_id=conversation_id,
        harness="ipx.native",
        plugin_config=plugin_config,
        permission_mode=mode,
        metadata={"agent_id": agent_id, "project_id": project_id, "task_id": task_id},
    ), HARNESS_ENGINE)
    plan = plan_result.plan
    if not plan_result.reused:
        save_checkpoint(db, auth["tenant"], run_id, "planner:0", "PLANNER", {
            "question": body.question, "limit": body.limit, "steps": [step.__dict__ for step in plan.steps],
        })
    if not plan.steps:
        if chat_client is None:
            raise HTTPException(403, "No enabled tool is available for this Agent")
        try:
            check_budget(db, auth["tenant"], run_id=run_id)
        except BudgetExceeded as error:
            # Fail the run with the budget message so the workbench shows why
            # the answer stopped, instead of a generic model failure.
            db.execute(
                "UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (RunState.FAILED.value, str(error)[:1000], run_id),
            )
            db.commit()
            append_run_event(
                auth["tenant"], run_id, {"type": "error", "detail": str(error)[:1000]},
                created_by=auth["sub"], permission_mode=mode,
            )
            raise HTTPException(402, str(error)) from None
        try:
            reply = chat_client.complete(
                [
                    {"role": "system", "content": DIRECT_ANSWER_PROMPT},
                    {"role": "user", "content": body.question},
                ],
                temperature=0.3,
                max_tokens=900,
            )
        except Exception as error:
            db.execute(
                "UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (RunState.FAILED.value, str(error)[:1000], run_id),
            )
            db.commit()
            append_run_event(
                auth["tenant"], run_id,
                {"type": "error", "detail": f"Model call failed: {error}"[:1000]},
                created_by=auth["sub"], permission_mode=mode,
            )
            raise HTTPException(502, f"Model call failed: {error}") from None
        answer_text = (reply.text or "").strip() or "暂时无法回答这个问题，请稍后再试。"
        db.execute("DELETE FROM agent_messages WHERE run_id=? AND role='assistant'", (run_id,))
        db.execute(
            "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,citations_json,sequence_no) "
            "VALUES(?,?,?,?,'assistant',?,?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
            (str(uuid.uuid4()), auth["tenant"], conversation_id, run_id, answer_text, "[]", conversation_id),
        )
        db.execute(
            "UPDATE agent_runs SET status=?,answer=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (RunState.COMPLETED.value, answer_text, run_id),
        )
        audit(db, auth, "agent.run.completed", "agent_run", run_id, {
            "knowledge_base_id": kb_id, "conversation_id": conversation_id,
            "steps": 0, "mode": "direct_answer",
        })
        db.commit()
        await verify_answer_guidance(answer_text, bundle=bundle, emit=emit)
        if reply.prompt_tokens or reply.completion_tokens:
            from services.model_gateway.usage import record_usage

            record_usage(
                db, auth["tenant"], "answer", model=reply.model,
                prompt_tokens=reply.prompt_tokens, completion_tokens=reply.completion_tokens,
                latency_ms=reply.latency_ms, run_id=run_id,
                details={"mode": "direct_answer"},
            )
        if not explicit_memories:
            try:
                from services.agent_runtime.memory import schedule_run_extraction

                schedule_run_extraction(
                    auth["tenant"], auth["sub"], agent_id, conversation_id, run_id,
                    model_profile_id=model_profile_id,
                )
            except Exception:
                import logging

                logging.getLogger("ipx.agent").warning("could not schedule memory extraction", exc_info=True)
        await emit({"type": "answer", "run_id": run_id, "answer": answer_text, "citations": []})
        await emit({
            "type": "done", "run_id": run_id, "conversation_id": conversation_id,
            "status": RunState.COMPLETED.value, "summary": "直接回答",
        })
        return {
            "run_id": run_id, "conversation_id": conversation_id,
            "status": RunState.COMPLETED.value,
            "answer": answer_text, "citations": [],
            "plan": plan.to_dict(), "steps": [], "summary": "直接回答",
            "mode": "direct_answer", "approval_id": None,
            "question_id": None, "question": None, "question_options": [],
        }
    await emit({
        "type": "plan",
        "run_id": run_id,
        "steps": [
            {
                "step_id": step.step_id,
                "tool": step.tool,
                **({"agent_name": step.arguments.get("agent_name")} if step.tool.startswith(("delegate", "spawn_agent")) and step.arguments.get("agent_name") else {}),
            }
            for step in plan.steps
        ],
    })
    # The knowledge base is implied by the endpoint, but an approval has to be
    # self-contained: once it pauses, the workflow executes the stored
    # arguments without the request context. The RAG plugin owns the ids, so it
    # stamps them onto its own steps.
    if rag is not None:
        rag.prepare_plan(plan)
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

    # 单次 run 的 guidance 工具状态：retrieve 次数由这里共享，上限 3 次。
    guidance_tool_state: dict[str, int] = {"retrieve_count": 0}

    async def builtin_handler(tool_name: str, tool_arguments: dict):
        """内置工具：知识检索、文档版本对比、互联网检索、Web 规范与工作区/交付物。"""
        if tool_name in WEB_GUIDANCE_TOOL_NAMES:
            from services.guidance import tools as guidance_tools

            return await guidance_tools.run_tool(
                tool_name, tool_arguments,
                db=db, tenant_id=auth["tenant"], run_id=run_id, emit=emit,
                state=guidance_tool_state,
            )
        if tool_name in WEB_TOOL_NAMES:
            from services.web_search.tools import run_tool

            return run_tool(tool_name, tool_arguments)
        if tool_name in WORKSPACE_TOOL_NAMES:
            return _workspace_tool(tool_name, tool_arguments)
        if tool_name == "compare_versions":
            if rag is None:
                raise RuntimeError("compare_versions requires a knowledge base")
            return _compare_versions_tool(db, auth, rag.kb_id, tool_arguments)
        if tool_name != KNOWLEDGE_SEARCH:
            raise RuntimeError(f"Tool {tool_name} has no builtin implementation")
        if rag is None:
            raise RuntimeError("knowledge_search requires a knowledge base")
        if mcp_endpoint:
            if not hmac_secret:
                raise RuntimeError("IPX_INTERNAL_HMAC_SECRET is required when MCP is enabled")
            payload = await call_ipx_tool(mcp_endpoint, auth["tenant"], auth["sub"], agent_id, hmac_secret, KNOWLEDGE_SEARCH, {
                "agent_id": agent_id, "knowledge_base_id": rag.kb_id,
                "query": tool_arguments.get("question") or body.question, "limit": body.limit,
            })
            return {"answer": payload["answer"], "citations": payload["citations"]}
        return rag.answer(
            tool_arguments.get("question") or body.question, body.limit,
        )

    async def streaming_builtin_handler(tool_name: str, tool_arguments: dict):
        """The same builtin tools, but the answer arrives while it is written.

        Only the knowledge search streams: it is the one tool whose result is
        a long piece of prose the user is waiting to read. Everything else
        keeps the blocking behaviour.
        """
        if tool_name != KNOWLEDGE_SEARCH:
            return await builtin_handler(tool_name, tool_arguments)
        if rag is None:
            raise RuntimeError("knowledge_search requires a knowledge base")
        if mcp_endpoint:
            if not hmac_secret:
                raise RuntimeError("IPX_INTERNAL_HMAC_SECRET is required when MCP is enabled")
            payload = await call_ipx_tool(
                mcp_endpoint, auth["tenant"], auth["sub"], agent_id, hmac_secret, KNOWLEDGE_SEARCH,
                {
                    "agent_id": agent_id, "knowledge_base_id": rag.kb_id,
                    "query": tool_arguments.get("question") or body.question, "limit": body.limit,
                },
                on_progress=lambda text: emit({"type": "delta", "run_id": run_id, "text": text}),
            )
            return {"answer": payload["answer"], "citations": payload["citations"]}
        return await rag.answer_streaming(
            tool_arguments.get("question") or body.question, body.limit,
            on_delta=lambda text: emit({"type": "delta", "run_id": run_id, "text": text}),
        )

    # Plugin L1：加载本租户启用的声明式插件。加载是 fail-closed 的——任何一条
    # 启用插件的声明非法都会让 run 失败，而不是静默跳过它的 deny hook。
    from packages.plugin_runtime import PluginPermissionError, PluginValidationError
    from services.plugin_runtime import load_runtime

    try:
        plugins = load_runtime(db, auth["tenant"])
    except (PluginValidationError, PluginPermissionError) as error:
        db.execute(
            "UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (RunState.FAILED.value, str(error)[:1000], run_id),
        )
        db.commit()
        append_run_event(
            auth["tenant"], run_id,
            {"type": "error", "detail": f"启用插件的声明非法：{error}"[:1000]},
            created_by=auth["sub"], permission_mode=mode,
        )
        raise HTTPException(500, f"启用的插件声明非法，本次运行已拒绝：{error}") from None
    async def question_handler(step: PlanStep, arguments: dict[str, Any]) -> dict[str, Any]:
        """Answer an ``ask_user`` step from the recorded question.

        On the first execution there is no answer yet: the question is
        persisted and the run pauses. On resume the same step is replayed and
        this handler returns the stored answer as its tool result.
        """
        from services.agent_runtime.orchestrator import TransientToolError

        # Small talk never needs clarification. LLM planners occasionally ignore
        # the prompt rule and turn a greeting into ask_user(question="hello"),
        # which leaves the user's chat parked in waiting_input indefinitely.
        if is_plain_greeting(body.question):
            return {
                "question": body.question,
                "answer": "你好！我是 IPX Agent，可以回答问题或协助你处理项目任务。",
                "answered": True,
            }

        row = _question_for_step(db, auth["tenant"], run_id, step.step_id)
        created = False
        question_id = ""
        question_text = str(arguments.get("question") or "").strip()[:500]
        options: list[str] = []
        if row is None:
            question_id, question_text, options, created = _open_question(
                db, auth["tenant"], run_id, step.step_id, arguments,
            )
            row = _question_for_step(db, auth["tenant"], run_id, step.step_id)
        if row is not None:
            question_id = str(row["id"])
            question_text = str(row["question"])
            raw_options = row["options_json"]
            options = raw_options if isinstance(raw_options, list) else json.loads(raw_options or "[]")
            if str(row["status"]) == "answered":
                return {
                    "question": question_text,
                    "answer": str(row["answer"]),
                    "answered": True,
                }
        if created:
            try:
                from services.api.push import notify_question_created

                notify_question_created(
                    db,
                    tenant_id=auth["tenant"],
                    user_id=auth["sub"],
                    run_id=run_id,
                    question_id=question_id,
                    question=question_text,
                )
            except Exception:
                # A notification must never turn a question into a failed step.
                pass
        await emit({
            "type": "question",
            "run_id": run_id,
            "question_id": question_id,
            "step_id": step.step_id,
            "question": question_text,
            "options": options,
        })
        raise TransientToolError(question_text, "question_required", question_id=question_id)

    executor = durable_executor(
        db, auth["tenant"], run_id,
        make_executor(
            db, auth["tenant"], identity, hmac_secret, run_id,
            streaming_builtin_handler if on_event is not None else builtin_handler,
            permission_mode=mode,
            plugins=plugins,
            question_handler=question_handler,
        ),
    )
    bindings.executor = executor
    bindings.run_plan = execute_plan
    try:
        outcomes = await HARNESS_ENGINE.execute(plan, bindings)
    except Exception as error:
        db.execute("UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (RunState.FAILED.value, str(error)[:1000], run_id))
        db.commit()
        append_run_event(
            auth["tenant"], run_id,
            {"type": "error", "detail": str(error)[:1000]},
            created_by=auth["sub"], permission_mode=mode,
        )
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
    waiting_input = [outcome for outcome in outcomes if outcome.status == STATUS_WAITING_INPUT]
    failed = [outcome for outcome in outcomes if outcome.status == "failed"]
    final_result = completed[-1].result if completed else None
    answer_text = result_to_answer(final_result) if final_result is not None else ""
    citations = result_to_citations(final_result) if final_result is not None else []

    cancelled = run_is_cancelled()
    if cancelled:
        # A cancel from the API wins even if the last step happened to finish
        # at the same moment. The run must not flip back to completed.
        answer_text = ""
        citations = []

    if failed and not completed and not cancelled:
        db.execute("UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (RunState.FAILED.value, failed[0].error, run_id))
        db.commit()
        await emit({"type": "error", "run_id": run_id, "detail": f"Tool execution failed: {failed[0].error}"})
        raise HTTPException(502, f"Tool execution failed: {failed[0].error}") from None

    approval_id = next((outcome.approval_id for outcome in outcomes if outcome.approval_id), None)
    question_id = next((outcome.question_id for outcome in outcomes if outcome.question_id), None)

    if waiting and not approval_id and not cancelled:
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
        append_run_event(
            auth["tenant"], run_id,
            {"type": "error", "detail": reason},
            created_by=auth["sub"], permission_mode=mode,
        )
        raise HTTPException(409, reason) from None

    status = RunState.COMPLETED.value
    if cancelled:
        status = "cancelled"
    else:
        if waiting_input:
            # The run pauses until the user answers the Agent's question.
            status = STATUS_WAITING_INPUT
        if waiting:
            # An approval pause is the stronger state: it needs an administrator.
            status = "waiting_approval"
    paused_question = waiting_input[0].error if waiting_input else ""
    # 把暂停等待用户回答的问题文本与选项一起返回，桌面端据此就地渲染追问，
    # 而不是让用户看到一句空荡荡的「没有返回答案」。
    question_options: list[str] = []
    if question_id:
        qrow = db.execute(
            "SELECT options_json FROM agent_run_questions WHERE id=? AND tenant_id=?",
            (question_id, auth["tenant"]),
        ).fetchone()
        if qrow:
            raw = qrow["options_json"]
            question_options = raw if isinstance(raw, list) else json.loads(raw or "[]")
    db.execute("DELETE FROM agent_messages WHERE run_id=? AND role='assistant'", (run_id,))
    db.execute(
        "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,citations_json,sequence_no) "
        "VALUES(?,?,?,?,'assistant',?,?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
        (str(uuid.uuid4()), auth["tenant"], conversation_id, run_id,
         "运行已取消" if cancelled else (answer_text or paused_question or summarize(outcomes)),
         json.dumps(citations, ensure_ascii=False, default=str), conversation_id),
    )
    db.execute("UPDATE agent_runs SET status=?,answer=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (status, answer_text, run_id))
    if status in {RunState.COMPLETED.value, "cancelled"}:
        db.execute(
            "UPDATE agent_run_questions SET status='cancelled',updated_at=CURRENT_TIMESTAMP "
            "WHERE tenant_id=? AND run_id=? AND status='pending'",
            (auth["tenant"], run_id),
        )
    audit(db, auth, "agent.run.cancelled" if cancelled else "agent.run.completed", "agent_run", run_id,
          {"knowledge_base_id": kb_id, "conversation_id": conversation_id, "steps": len(plan.steps)})
    db.commit()
    if status == RunState.COMPLETED.value:
        await verify_answer_guidance(
            answer_text or summarize(outcomes), bundle=bundle, emit=emit
        )
        if not explicit_memories:
            try:
                from services.agent_runtime.memory import schedule_run_extraction

                schedule_run_extraction(
                    auth["tenant"], auth["sub"], agent_id, conversation_id, run_id,
                    model_profile_id=model_profile_id,
                )
            except Exception:
                import logging

                logging.getLogger("ipx.agent").warning("could not schedule memory extraction", exc_info=True)
    if status not in {STATUS_WAITING_INPUT, "cancelled"}:
        await emit({
            "type": "answer",
            "run_id": run_id,
            "answer": answer_text or summarize(outcomes),
            "citations": citations,
        })
    if status == RunState.COMPLETED.value:
        try:
            from services.agent_runtime import learning

            if learning.enabled():
                learning.create_candidate_from_run(db, auth["tenant"], run_id, auth["sub"])
        except Exception:  # learning must never fail a completed run
            import logging

            logging.getLogger("ipx.agent").warning("learning candidate creation failed", exc_info=True)
    if approval_id and not cancelled:
        await dispatch_approval(db, auth["tenant"], approval_id, run_id)

    await emit({
        "type": "done",
        "run_id": run_id,
        "conversation_id": conversation_id,
        "status": status,
        "approval_id": approval_id,
        "question_id": question_id,
        "summary": summarize(outcomes),
    })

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
        # Non-null only while the run is paused waiting for the user's answer.
        "question_id": question_id,
        # 暂停追问的正文与选项；仅在 waiting_input 状态下非空。
        "question": paused_question or None,
        "question_options": question_options,
    }


async def _execute_external_run(
    *,
    db,
    auth,
    run_id: str,
    kb_id: str,
    conversation_id: str,
    agent_id: str,
    question: str,
    mode: str,
    harness,
    emit,
) -> dict[str, Any]:
    """Execute a Run through an external Harness process.

    The Run, conversation and user message already exist; this function owns
    the step records, assistant message, usage and terminal events. Failures
    are written to ``agent_runs`` before the HTTP error is raised so the
    timeline and the Run detail agree.
    """
    from services.agent_runtime.external import ExternalHarnessError
    from services.harness_plugins.agent_runtime import assemble as assemble_external_runtime
    from services.workspace.store import ensure_workspace, workspace_dir

    workspace = ensure_workspace(db, auth["tenant"], auth["sub"], agent_id, run_id=run_id)
    root = str(workspace_dir(auth["tenant"], workspace["id"]))
    protocol = getattr(harness.adapter, "protocol", "ipx-jsonl")
    runtime = assemble_external_runtime(
        config=harness.config, kind=harness.kind, workspace_dir=root, agent_id=agent_id,
    )
    request = RunRequest(
        tenant_id=auth["tenant"],
        user_id=auth["sub"],
        question=question,
        conversation_id=conversation_id,
        harness="ipx.agent.external",
        permission_mode=mode,
        metadata={
            "run_id": run_id,
            "agent_id": agent_id,
            "harness_id": harness.harness_id,
            "harness_kind": harness.kind,
            "protocol": protocol,
        },
    )
    try:
        result = await runtime.execute(request, emit)
    except ExternalHarnessError as error:
        detail = str(error)[:1000]
        db.execute(
            "UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (RunState.FAILED.value, detail, run_id),
        )
        db.commit()
        await emit({"type": "error", "run_id": run_id, "detail": detail})
        raise HTTPException(504 if error.timeout else 502, detail) from None

    for index, step in enumerate(result.steps, start=1):
        payload = step.as_dict()
        db.execute(
            "INSERT INTO agent_run_steps(id,tenant_id,run_id,step_index,tool_name,status,arguments_json,result_json,error,created_at,completed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP) "
            "ON CONFLICT(run_id,step_index) DO UPDATE SET status=excluded.status,result_json=excluded.result_json,error=excluded.error,completed_at=CURRENT_TIMESTAMP",
            (
                str(uuid.uuid4()), auth["tenant"], run_id, index, step.tool, step.status,
                json.dumps(payload["arguments"], ensure_ascii=False, default=str),
                json.dumps(payload["result"], ensure_ascii=False, default=str)
                if payload["result"] is not None else "{}",
                step.error or "",
            ),
        )

    db.execute("DELETE FROM agent_messages WHERE run_id=? AND role='assistant'", (run_id,))
    db.execute(
        "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,citations_json,sequence_no) "
        "VALUES(?,?,?,?,'assistant',?,?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
        (
            str(uuid.uuid4()), auth["tenant"], conversation_id, run_id, result.answer,
            json.dumps(result.citations, ensure_ascii=False, default=str), conversation_id,
        ),
    )
    db.execute(
        "UPDATE agent_runs SET status=?,answer=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (RunState.COMPLETED.value, result.answer, run_id),
    )
    audit(db, auth, "agent.run.completed", "agent_run", run_id, {
        "knowledge_base_id": kb_id,
        "conversation_id": conversation_id,
        "steps": len(result.steps),
        "harness_id": harness.harness_id,
        "harness_kind": harness.kind,
    })
    db.commit()

    usage = result.usage
    if usage.prompt_tokens or usage.completion_tokens:
        from services.model_gateway.usage import record_usage

        record_usage(
            db, auth["tenant"], "answer",
            model=usage.model,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            run_id=run_id,
            details={"harness": harness.name, "harness_kind": harness.kind},
        )
    try:
        from services.agent_runtime import learning

        if learning.enabled():
            learning.create_candidate_from_run(db, auth["tenant"], run_id, auth["sub"])
    except Exception:  # learning must never fail a completed run
        import logging

        logging.getLogger("ipx.agent").warning("learning candidate creation failed", exc_info=True)

    summary = f"{harness.name} · {len(result.steps)} 个工具调用"
    await emit({
        "type": "answer",
        "run_id": run_id,
        "answer": result.answer,
        "citations": result.citations,
    })
    await emit({
        "type": "done",
        "run_id": run_id,
        "conversation_id": conversation_id,
        "status": RunState.COMPLETED.value,
        "summary": summary,
    })
    return {
        "run_id": run_id,
        "conversation_id": conversation_id,
        "status": RunState.COMPLETED.value,
        "question": question,
        "answer": result.answer,
        "citations": result.citations,
        "plan": {"question": question, "steps": []},
        "steps": [step.as_dict() for step in result.steps],
        "summary": summary,
        "mode": "external-harness",
    }


@router.post("/api/knowledge-bases/{kb_id}/agent")
async def run_agent(kb_id: str, body: QueryRequest, auth=Depends(current_user), db=Depends(get_db)):
    return await execute_agent_run(kb_id, body, auth, db)


@router.post("/api/agent/chat")
async def chat_without_knowledge_base(body: QueryRequest, auth=Depends(current_user), db=Depends(get_db)):
    """不绑定知识库的 Agent 对话。

    桌面工作区的 Computer Use / 本地工具场景不需要知识库：此时检索类工具会被
    过滤掉，其余已绑定的工具（设备工具、工作区、命令执行等）照常规划与审批。
    """
    return await execute_agent_run(None, body, auth, db)


@router.post("/api/agent/runs", status_code=201)
async def create_agent_run(body: AgentRunRequest, auth=Depends(current_user), db=Depends(get_db)):
    query = QueryRequest(
        question=body.question, limit=body.limit,
        conversation_id=body.conversation_id, agent_id=body.agent_id,
        project_id=body.project_id, permission_mode=body.permission_mode,
        model_profile_id=body.model_profile_id,
    )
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
    if row["status"] == "waiting_input":
        raise HTTPException(409, "Run is awaiting an answer")
    return await execute_agent_run(
        row["knowledge_base_id"],
        QueryRequest(question=row["question"], agent_id=row["agent_id"]),
        auth, db, run_id,
        tool_policy={"allowed_tools": row["allowed_tools"] or [], "max_risk_level": row["max_risk_level"]},
    )


@router.post("/api/agent/runs/{run_id}/cancel")
async def cancel_agent_run(
    run_id: str,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Cancel a queued, running or paused run.

    Cancellation is cooperative between steps: a tool already in flight is not
    interrupted, but no new step starts and a later finalisation cannot flip
    the run back to completed.
    """
    row = db.execute(
        "SELECT r.status,r.user_id,er.permission_mode "
        "FROM agent_runs r "
        "LEFT JOIN execution_runs er ON er.id=r.id AND er.tenant_id=r.tenant_id "
        "WHERE r.id=? AND r.tenant_id=?",
        (run_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Run not found")
    if str(row["user_id"] or "") != str(auth["sub"]) and not is_admin(db, auth):
        raise HTTPException(403, "Run is not visible to this user")
    if row["status"] in {"completed", "failed", "cancelled"}:
        raise HTTPException(409, "Run has already finished")
    db.execute(
        "UPDATE agent_runs SET status='cancelled',answer='',updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    )
    db.execute(
        "UPDATE execution_runs SET status='cancelled',completed_at=COALESCE(completed_at,now()) "
        "WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    )
    db.execute(
        "UPDATE agent_run_questions SET status='cancelled',updated_at=CURRENT_TIMESTAMP "
        "WHERE tenant_id=? AND run_id=? AND status='pending'",
        (auth["tenant"], run_id),
    )
    db.execute(
        "UPDATE tool_executions SET status='cancelled',completed_at=COALESCE(completed_at,now()) "
        "WHERE tenant_id=? AND run_id=? AND status='waiting_approval'",
        (auth["tenant"], run_id),
    )
    db.execute(
        "UPDATE tool_approvals a SET status='expired',reason='Run cancelled',"
        "resolved_by=?,resolved_at=now() "
        "FROM tool_executions e "
        "WHERE a.execution_id=e.id AND a.tenant_id=e.tenant_id "
        "AND e.tenant_id=? AND e.run_id=? AND a.status='pending'",
        (auth["sub"], auth["tenant"], run_id),
    )
    audit(db, auth, "agent.run.cancelled", "agent_run", run_id, {"from_status": row["status"]})
    db.commit()
    append_run_event(
        auth["tenant"], run_id,
        {"type": "done", "run_id": run_id, "status": "cancelled", "summary": "运行已取消"},
        created_by=auth["sub"],
        permission_mode=str(row["permission_mode"] or "default"),
    )
    return {"run_id": run_id, "status": "cancelled"}


@router.post("/api/agent/runs/{run_id}/retry")
async def retry_agent_run(
    run_id: str,
    background_tasks: BackgroundTasks,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Restart a failed or cancelled run from its plan checkpoint.

    Succeeded tool calls replay from the durable record. A run with a tool call
    whose outcome is unknown (``STARTED``/``UNCERTAIN``) is refused: retrying it
    could repeat a side effect that may already have happened.
    """
    row = db.execute(
        "SELECT r.status,r.user_id,r.error,er.permission_mode "
        "FROM agent_runs r "
        "LEFT JOIN execution_runs er ON er.id=r.id AND er.tenant_id=r.tenant_id "
        "WHERE r.id=? AND r.tenant_id=?",
        (run_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Run not found")
    if str(row["user_id"] or "") != str(auth["sub"]):
        raise HTTPException(403, "Only the run owner can retry it")
    if row["status"] not in {"failed", "cancelled", "dispatch_failed"}:
        raise HTTPException(409, "Only failed or cancelled runs can be retried")
    uncertain = db.execute(
        "SELECT count(*) AS n FROM agent_tool_executions "
        "WHERE tenant_id=? AND run_id=? AND status IN ('STARTED','UNCERTAIN')",
        (auth["tenant"], run_id),
    ).fetchone()
    if uncertain and int(uncertain["n"]) > 0:
        raise HTTPException(409, "上一次工具调用的结果不确定，需人工核对后再重试")
    db.execute(
        "UPDATE agent_runs SET status='running',answer='',error='',updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    )
    db.execute(
        "UPDATE execution_runs SET status='running',completed_at=NULL "
        "WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    )
    # A question cancelled together with the run is asked again on retry.
    db.execute(
        "UPDATE agent_run_questions SET status='pending',answer='',answered_by=NULL,"
        "answered_at=NULL,updated_at=CURRENT_TIMESTAMP "
        "WHERE tenant_id=? AND run_id=? AND status='cancelled'",
        (auth["tenant"], run_id),
    )
    audit(db, auth, "agent.run.retried", "agent_run", run_id, {"from_status": row["status"]})
    db.commit()
    background_tasks.add_task(resume_run_in_background, auth["tenant"], str(row["user_id"]), run_id)
    return {"run_id": run_id, "status": "running"}


def _run_for_tool_ledger(db, auth, run_id: str):
    """The run, visible to its owner or a tenant administrator, else 404."""
    row = db.execute(
        "SELECT id,user_id,status FROM agent_runs WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Run not found")
    if str(row["user_id"] or "") != str(auth["sub"]) and not is_admin(db, auth):
        raise HTTPException(404, "Run not found")
    return row


def _tool_execution_item(row) -> dict:
    """One ledger row with the evidence an operator needs to reconcile it."""
    raw_arguments = row["arguments_json"]
    if isinstance(raw_arguments, dict):
        arguments = raw_arguments
    else:
        try:
            arguments = json.loads(raw_arguments or "{}")
        except (TypeError, ValueError):
            arguments = {}
    result_summary = ""
    if row["result_json"]:
        text = (
            row["result_json"]
            if isinstance(row["result_json"], str)
            else canonical_json(row["result_json"])
        )
        result_summary = text if len(text) <= 400 else f"{text[:400]}…"
    reconciliation = None
    if row["reconciliation_outcome"]:
        reconciliation = {
            "outcome": row["reconciliation_outcome"],
            "note": row["reconciliation_note"],
            "by": str(row["reconciled_by"] or ""),
            "at": row["reconciled_at"],
        }
    return {
        "id": str(row["id"]),
        "tool_call_id": row["tool_call_id"],
        "tool_name": row["tool_name"],
        "status": row["status"],
        "arguments": arguments if isinstance(arguments, dict) else {},
        "arguments_sha256": row["arguments_sha256"],
        "idempotency_key": row["idempotency_key"],
        "attempt_count": int(row["attempt_count"] or 0),
        "error": row["error"] or "",
        "result_summary": result_summary,
        "reconciliation": reconciliation,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@router.get("/api/agent/runs/{run_id}/tool-executions")
def list_agent_run_tool_executions(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Execution ledger for one run: what was called, with what, and how it ended.

    An ``UNCERTAIN`` row is the evidence behind a refused retry, so the run
    owner (or an administrator reconciling on their behalf) can inspect it
    instead of only learning that manual reconciliation is required.
    """
    _run_for_tool_ledger(db, auth, run_id)
    rows = db.execute(
        "SELECT id,tool_call_id,tool_name,status,arguments_json,arguments_sha256,idempotency_key,"
        "attempt_count,error,result_json,reconciliation_outcome,reconciliation_note,"
        "reconciled_by,reconciled_at,created_at,updated_at "
        "FROM agent_tool_executions WHERE tenant_id=? AND run_id=? "
        "ORDER BY created_at,tool_call_id",
        (auth["tenant"], run_id),
    ).fetchall()
    items = [_tool_execution_item(row) for row in rows]
    return {
        "run_id": run_id,
        "executions": items,
        "uncertain_count": sum(1 for item in items if item["status"] in {"STARTED", "UNCERTAIN"}),
    }


@router.post("/api/agent/runs/{run_id}/tool-executions/{execution_id}/reconcile")
def reconcile_agent_tool_execution(
    run_id: str,
    execution_id: str,
    body: ToolReconciliationRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Resolve a tool call whose outcome is unknown.

    ``succeeded`` stores the operator's verified result, so resuming the run
    replays it instead of calling the tool a second time. ``no_side_effect``
    releases the claim, so resuming calls the tool again. Both require the
    operator's evidence and write it to the audit log. While the run may still
    be executing, a call could legitimately be in flight, so both are refused.
    """
    run = _run_for_tool_ledger(db, auth, run_id)
    if str(run["status"]) in ACTIVE_RUN_STATUSES:
        raise HTTPException(409, "运行仍在进行，工具调用可能仍在执行，结束后再核对")
    row = db.execute(
        "SELECT id,tool_call_id,tool_name,status,idempotency_key,error "
        "FROM agent_tool_executions WHERE id=? AND tenant_id=? AND run_id=?",
        (execution_id, auth["tenant"], run_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Tool execution not found")
    previous = str(row["status"])
    if previous not in {"STARTED", "UNCERTAIN"}:
        raise HTTPException(409, "工具调用已有确定结果，无需核对")
    note = body.note.strip()
    if len(note) < 4:
        raise HTTPException(422, "请填写核对依据")
    if body.outcome == "succeeded":
        result = body.result if body.result is not None else {
            "reconciled": True,
            "outcome": "succeeded",
            "note": note,
        }
        changed = db.execute(
            "UPDATE agent_tool_executions SET status='SUCCEEDED',result_json=?,error='',"
            "reconciliation_outcome='succeeded',reconciliation_note=?,reconciled_by=?,"
            "reconciled_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND run_id=? AND status IN ('STARTED','UNCERTAIN')",
            (canonical_json(result), note, auth["sub"], execution_id, auth["tenant"], run_id),
        ).rowcount
        resolved_status = "SUCCEEDED"
    else:
        changed = db.execute(
            "DELETE FROM agent_tool_executions "
            "WHERE id=? AND tenant_id=? AND run_id=? AND status IN ('STARTED','UNCERTAIN')",
            (execution_id, auth["tenant"], run_id),
        ).rowcount
        resolved_status = "RELEASED"
    if changed != 1:
        db.rollback()
        raise HTTPException(409, "工具调用状态已变化，请刷新后重试")
    remaining = db.execute(
        "SELECT count(*) AS n FROM agent_tool_executions "
        "WHERE tenant_id=? AND run_id=? AND status IN ('STARTED','UNCERTAIN')",
        (auth["tenant"], run_id),
    ).fetchone()
    # ``no_side_effect`` deletes the row, so the audit entry is the durable
    # record of who decided the call never left the process.
    audit(db, auth, "agent.tool.reconciled", "agent_tool_execution", execution_id, {
        "run_id": run_id,
        "tool_call_id": row["tool_call_id"],
        "tool_name": row["tool_name"],
        "idempotency_key": row["idempotency_key"],
        "outcome": body.outcome,
        "note": note,
        "previous_status": previous,
        "previous_error": str(row["error"] or "")[:1000],
    })
    db.commit()
    return {
        "run_id": run_id,
        "execution_id": execution_id,
        "status": resolved_status,
        "outcome": body.outcome,
        "uncertain_remaining": int(remaining["n"]),
    }


async def resume_run_in_background(tenant_id: str, user_id: str, run_id: str) -> None:
    """Continue a run after an answer or a retry.

    A background task owns its own connection: the request-scoped one is
    already being torn down. Any failure is written back to the run so the
    caller never has to poll a run that silently stopped.
    """
    from services.api.database import connect

    db = connect(tenant_id)
    try:
        row = db.execute(
            "SELECT knowledge_base_id,question,agent_id,status,allowed_tools,max_risk_level "
            "FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=?",
            (run_id, tenant_id, user_id),
        ).fetchone()
        if not row or row["status"] != "running":
            return
        await execute_agent_run(
            row["knowledge_base_id"],
            QueryRequest(question=row["question"], agent_id=row["agent_id"]),
            {"tenant": tenant_id, "sub": user_id}, db, run_id,
            tool_policy={"allowed_tools": row["allowed_tools"] or [], "max_risk_level": row["max_risk_level"]},
        )
    except Exception as error:
        detail = f"回答已保存，但恢复运行失败：{error}"[:1000]
        try:
            db.rollback()
            db.execute(
                "UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='running'",
                (detail, run_id, tenant_id),
            )
            db.execute(
                "UPDATE execution_runs SET status='failed',completed_at=now() WHERE id=? AND tenant_id=?",
                (run_id, tenant_id),
            )
            db.commit()
        except Exception:
            pass
        try:
            append_run_event(
                tenant_id, run_id, {"type": "error", "detail": detail}, created_by=user_id,
            )
        except Exception:
            pass
    finally:
        db.close()


@router.post("/api/agent/questions/{question_id}/answer")
async def answer_agent_question(
    question_id: str,
    body: AgentQuestionAnswerRequest,
    background_tasks: BackgroundTasks,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Answer an Agent question and continue its run.

    The question and the run state are claimed in one transaction, so a
    duplicate or late answer can never resume the same run twice.
    """
    row = db.execute(
        "SELECT q.id,q.run_id,q.status,q.answer,r.user_id AS run_user_id,"
        "r.status AS run_status,r.permission_mode "
        "FROM agent_run_questions q "
        "JOIN agent_runs r ON r.id=q.run_id AND r.tenant_id=q.tenant_id "
        "WHERE q.id=? AND q.tenant_id=?",
        (question_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Question not found")
    if str(row["run_user_id"]) != str(auth["sub"]) and not is_admin(db, auth):
        raise HTTPException(403, "Question is not visible to this user")
    if row["status"] != "pending":
        raise HTTPException(409, "Question has already been answered")
    if row["run_status"] != "waiting_input":
        raise HTTPException(409, "Run is not waiting for an answer")
    answer = body.answer.strip()
    if not answer:
        raise HTTPException(422, "Answer must not be empty")
    changed = db.execute(
        "UPDATE agent_run_questions SET status='answered',answer=?,answered_by=?,"
        "answered_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND tenant_id=? AND status='pending'",
        (answer, auth["sub"], question_id, auth["tenant"]),
    ).rowcount
    if changed != 1:
        db.rollback()
        raise HTTPException(409, "Question has already been answered")
    db.execute(
        "UPDATE agent_runs SET status='running',updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND tenant_id=? AND status='waiting_input'",
        (row["run_id"], auth["tenant"]),
    )
    db.execute(
        "UPDATE execution_runs SET status='running' WHERE id=? AND tenant_id=?",
        (row["run_id"], auth["tenant"]),
    )
    audit(
        db, auth, "agent.question.answered", "agent_run", str(row["run_id"]),
        {"question_id": question_id, "answer_chars": len(answer)},
    )
    db.commit()
    append_run_event(
        auth["tenant"], str(row["run_id"]),
        {
            "type": "question_answered",
            "run_id": str(row["run_id"]),
            "question_id": question_id,
            "answer_chars": len(answer),
        },
        created_by=auth["sub"],
        permission_mode=str(row["permission_mode"] or "default"),
    )
    background_tasks.add_task(
        resume_run_in_background, str(auth["tenant"]), str(row["run_user_id"]), str(row["run_id"]),
    )
    return {"question_id": question_id, "run_id": str(row["run_id"]), "status": "answered"}


@router.get("/api/agent/runs/{run_id}/question")
def get_agent_run_question(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """The pending question a paused run is waiting for.

    The phone polls this alongside the run detail; answering goes through the
    existing ``/api/agent/questions/{id}/answer`` endpoint so the run can only
    be resumed once.
    """
    run = db.execute(
        "SELECT status FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=?",
        (run_id, auth["tenant"], auth["sub"]),
    ).fetchone()
    if not run:
        raise HTTPException(404, "Agent run not found")
    row = db.execute(
        "SELECT id,question,options_json,created_at FROM agent_run_questions "
        "WHERE tenant_id=? AND run_id=? AND status='pending' "
        "ORDER BY created_at DESC LIMIT 1",
        (auth["tenant"], run_id),
    ).fetchone()
    if not row:
        return {"question": None}
    return {
        "question": {
            "id": str(row["id"]),
            "question": row["question"],
            "options": json.loads(row["options_json"] or "[]"),
            "created_at": row["created_at"],
        },
    }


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
        "r.knowledge_base_id,r.permission_mode,r.definition_snapshot,a.name AS agent_name,k.name AS knowledge_base_name,"
        "(SELECT COUNT(*) FROM agent_run_steps s WHERE s.run_id=r.id) AS step_count "
        "FROM agent_runs r "
        "LEFT JOIN agent_definitions a ON a.id=r.agent_id AND a.tenant_id=r.tenant_id "
        "LEFT JOIN knowledge_bases k ON k.id=r.knowledge_base_id AND k.tenant_id=r.tenant_id "
        "WHERE r.tenant_id=? AND r.user_id=? ORDER BY r.created_at DESC LIMIT ?",
        (auth["tenant"], auth["sub"], limit),
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        snapshot = item.pop("definition_snapshot", None)
        if isinstance(snapshot, str):
            try:
                snapshot = json.loads(snapshot)
            except ValueError:
                snapshot = {}
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        profile_id = str(snapshot.get("run_model_profile_id") or "").strip()
        if snapshot.get("run_model"):
            item["model"] = snapshot["run_model"]
        if profile_id:
            profile = db.execute(
                "SELECT p.name AS profile_name,p.model,v.name AS provider_name "
                "FROM model_profiles p JOIN model_providers v "
                "ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
                "WHERE p.id=? AND p.tenant_id=?",
                (profile_id, auth["tenant"]),
            ).fetchone()
            if profile:
                item["model_profile_name"] = profile["profile_name"]
                item["model"] = profile["model"]
                item["model_provider_name"] = profile["provider_name"]
        result.append(item)
    return result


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

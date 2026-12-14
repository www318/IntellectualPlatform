"""Agent definitions, tool bindings, tool executions and Agent runs."""
from __future__ import annotations

import asyncio
import base64
import difflib
import json
import logging
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Awaitable, Callable  # noqa: F401 - execute_agent_run 门面的签名注解

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from services.agent_runtime.approval_gate import is_self_approvable_device_tool, snapshot_digest
from services.agent_runtime.harness_approval import is_harness_step
from services.agent_runtime.core import ToolRegistry
from services.agent_runtime.device_tools import call_device_tool
from services.agent_runtime.durable import (
    canonical_json,
    record_completed_call,
    uncertain_calls,
)
from services.agent_runtime.mcp_gateway import dispatch_remote_tool
from services.agent_runtime.orchestrator import tool_result_summary
from services.agent_runtime.redaction import redact_json
from services.agent_runtime.run import execute as _agent_run_execute
from services.agent_runtime.run.helpers import (  # noqa: F401 - 私有辅助函数与 load_bound_tools 只做 re-export
    BROWSER_TOOL_NAMES,
    MAX_RESUME_ROUNDS,
    RESUME_LEASE,
    RESUME_LEASE_SWEEP_SECONDS,
    _ensure_root_listing,
    _injected_context_extras,
    _is_local_file_request,
    _looks_like_tool_payload,
    _redirect_file_tool,
    _step_review_fields,
    _stream_completion,
    load_bound_tools,
)
from services.api.agent_versions import diff_versions, ensure_agent_version, rollback_to_version
from services.api.database import get_db, is_integrity_error
from services.api.execution_events import append_run_event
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
from services.harness_plugins.assembly import assemble_run_plugins  # noqa: F401 - 门面同步的替换入口
from services.harness_plugins.rag_knowledge import (
    KNOWLEDGE_SEARCH,
    answer as knowledge_rag_answer,
)
from services.knowledge_graph.tools import (
    KG_TOOL_DESCRIPTIONS,
    KG_TOOL_NAMES,
    KG_TOOL_SCHEMAS,
)
from services.model_gateway.client import get_chat_client, profile_client  # noqa: F401 - 门面同步的替换入口

router = APIRouter()


#: Run states in which a tool call may still be in flight. Reconciling one of
#: those rows would race a live executor, so the endpoint refuses them.
ACTIVE_RUN_STATUSES = {"queued", "running", "waiting_approval", "waiting_input", "in_progress"}


# --- response models -------------------------------------------------------
# See costs.py for the pattern: extra="allow" plus response_model_exclude_unset
# keeps the wire format compatible while publishing the shape. Fields whose
# runtime type depends on the driver (timestamps, JSONB columns returned as
# text by the PostgreSQL wrapper) are typed Any.


class AgentBuiltinToolAnnotations(BaseModel):
    model_config = ConfigDict(extra="allow")

    readOnlyHint: bool
    destructiveHint: bool


class AgentBuiltinTool(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    description: str
    inputSchema: dict[str, Any]
    annotations: AgentBuiltinToolAnnotations


class AgentBuiltinToolsResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    tools: list[AgentBuiltinTool]


class AgentToolRegistryEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    version: str
    description: str
    input_schema_json: Any = None
    input_schema: dict[str, Any] = Field(default_factory=dict)
    transport: str
    server_id: str | None = None
    enabled: bool
    risk_level: str
    created_at: Any = None


class AgentSummary(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str | None = None
    status: str
    max_steps: int
    is_builtin: bool
    created_at: Any = None


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str | None = None
    max_steps: int
    status: str
    harness_id: str | None = None
    harness_name: str | None = None
    model_profile_id: str | None = None
    model_profile_name: str | None = None
    system_prompt: str | None = None
    is_builtin: bool
    agent_version_id: str | None = None
    agent_version: int
    version_created_at: Any = None


class AgentVersionRef(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    version: int


class AgentVersionDiffChange(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    field: str
    from_: Any = Field(alias="from")
    to: Any = None


class AgentVersionDiff(BaseModel):
    model_config = ConfigDict(extra="allow")

    version_a: AgentVersionRef
    version_b: AgentVersionRef
    changed_fields: list[str]
    changes: list[AgentVersionDiffChange]


class AgentVersion(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    version: int
    name: str
    description: str | None = None
    system_prompt: str | None = None
    harness_id: str | None = None
    model_profile_id: str | None = None
    tool_ids: list[Any] = Field(default_factory=list)
    policy: dict[str, Any] = Field(default_factory=dict)
    created_at: Any = None


class AgentVersionReleased(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    agent_id: str
    agent_version_id: str
    version: int
    environment: str
    release_status: str


class AgentVersionRollback(BaseModel):
    model_config = ConfigDict(extra="allow")

    agent_id: str
    restored_from_version_id: str
    new_version: int
    new_version_id: str


class AgentDirectoryEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str | None = None
    status: str
    max_steps: int
    is_builtin: bool
    created_at: Any = None
    tool_count: int
    skill_count: int
    schedule_count: int
    run_count: int
    last_run_status: str | None = None
    last_run_at: Any = None
    tools: list[str] = Field(default_factory=list)


class AgentCreated(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    status: str
    tools: list[str] = Field(default_factory=list)
    agent_version_id: str | None = None
    version: int


class AgentDefinitionTool(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    version: str
    requires_approval: bool


class AgentDefinitionConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    agent_id: str
    name: str
    description: str | None = None
    max_steps: int
    system_prompt: str
    harness_id: str | None = None
    model_profile_id: str | None = None
    tools: list[AgentDefinitionTool] = Field(default_factory=list)
    policy: dict[str, Any] = Field(default_factory=dict)


class AgentUpdated(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    agent_version_id: str | None = None
    version: int
    config: AgentDefinitionConfig | None = None


class AgentToolBindingResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    agent_id: str
    tool_id: str
    enabled: bool
    requires_approval: bool
    agent_version_id: str | None = None
    version: int


class AgentDuplicated(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    source_agent_id: str
    agent_version_id: str | None = None
    version: int


class AgentTenantTool(BaseModel):
    model_config = ConfigDict(extra="allow")

    tool_id: str
    name: str
    version: str
    description: str | None = None
    input_schema: dict[str, Any] = Field(default_factory=dict)
    risk_level: str
    transport: str
    remote_name: str
    endpoint_url: str | None = None
    enabled: bool
    binding_count: int


class AgentSkillBinding(BaseModel):
    model_config = ConfigDict(extra="allow")

    skill_id: str
    name: str
    description: str
    version: int
    head_version: int
    enabled: bool


class AgentSkillBound(BaseModel):
    model_config = ConfigDict(extra="allow")

    agent_id: str
    skill_id: str
    version: int
    enabled: bool


class AgentTool(BaseModel):
    model_config = ConfigDict(extra="allow")

    tool_id: str
    name: str
    version: str
    description: str | None = None
    input_schema: dict[str, Any] = Field(default_factory=dict)
    risk_level: str
    transport: str
    remote_name: str
    endpoint_url: str | None = None
    enabled: bool
    requires_approval: bool


class ToolExecutionRecord(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    agent_id: str | None = None
    run_id: str | None = None
    requested_by: str | None = None
    tool_name: str
    tool_version: str
    endpoint_url: str
    status: str
    arguments_json: Any = None
    result_json: Any = None
    error: str
    duration_ms: int
    created_at: Any = None
    completed_at: Any = None
    transport: str | None = None
    risk_level: str | None = None
    arguments: Any = None
    result: Any = None


class AgentWorkspaceWriteDiff(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str
    diff: str
    added: int
    removed: int
    created: bool
    truncated: bool
    binary: bool


class AgentToolApproval(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    execution_id: str
    run_id: str | None = None
    agent_id: str | None = None
    requested_by: str
    resolved_by: str | None = None
    approver_user_id: str | None = None
    status: str
    reason: str
    expires_at: Any = None
    created_at: Any = None
    resolved_at: Any = None
    tool_name: str
    arguments_json: Any = None
    execution_status: str
    execution_result: Any = None
    execution_error: str | None = None
    execution_completed_at: Any = None
    risk_level: str | None = None
    transport: str | None = None
    requested_email: str | None = None
    resolved_email: str | None = None
    approver_email: str | None = None
    feishu_origin: bool
    feishu_notified_at: Any = None
    arguments: Any = None


class AgentToolApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="allow")

    approval_id: str
    status: str
    pending_execution: bool | None = None
    workflow_id: str | None = None
    result: Any = None


class ModelUsageItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    purpose: str
    model: str
    calls: int
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
    ok_calls: int


class ModelUsageReport(BaseModel):
    model_config = ConfigDict(extra="allow")

    days: int
    total_calls: int
    total_prompt_tokens: int
    total_completion_tokens: int
    items: list[ModelUsageItem]


class AgentRunPlanStep(BaseModel):
    model_config = ConfigDict(extra="allow")

    step_id: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)
    description: str = ""


class AgentRunPlan(BaseModel):
    model_config = ConfigDict(extra="allow")

    question: str
    steps: list[AgentRunPlanStep] = Field(default_factory=list)


class AgentRunResultStep(BaseModel):
    model_config = ConfigDict(extra="allow")

    step_id: str
    tool: str
    status: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: Any = None
    error: str | None = None
    duration_ms: int = 0
    attempts: int | None = None
    approval_id: str | None = None
    question_id: str | None = None


class AgentRunResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    conversation_id: str | None = None
    status: str
    question: str | None = None
    answer: str | None = None
    citations: list[dict[str, Any]] | None = None
    plan: AgentRunPlan | None = None
    steps: list[AgentRunResultStep] | None = None
    summary: str | None = None
    mode: str | None = None
    approval_id: str | None = None
    question_id: str | None = None
    question_options: list[Any] | None = None
    reused: bool | None = None
    abandoned: bool | None = None


class AgentRunStatus(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    status: str


class AgentToolReconciliation(BaseModel):
    model_config = ConfigDict(extra="allow")

    outcome: str
    note: str | None = None
    by: str = ""
    at: Any = None


class AgentRunToolExecution(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tool_call_id: str | None = None
    tool_name: str
    status: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    arguments_sha256: str | None = None
    idempotency_key: str | None = None
    attempt_count: int = 0
    error: str = ""
    result_summary: str = ""
    reconciliation: AgentToolReconciliation | None = None
    created_at: Any = None
    updated_at: Any = None


class AgentRunToolExecutions(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    executions: list[AgentRunToolExecution]
    uncertain_count: int


class AgentToolReconciliationResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: str
    execution_id: str
    status: str
    outcome: str
    uncertain_remaining: int


class AgentRunQuestion(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    question: str
    options: list[Any] = Field(default_factory=list)
    created_at: Any = None


class AgentRunQuestionResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    question: AgentRunQuestion | None = None


class AgentQuestionAnswered(BaseModel):
    model_config = ConfigDict(extra="allow")

    question_id: str
    run_id: str
    status: str


class AgentRunStep(BaseModel):
    model_config = ConfigDict(extra="allow")

    step_index: int
    step_id: str | None = None
    tool_name: str
    status: str
    arguments_json: Any = None
    result_json: Any = None
    error: str
    purpose: str | None = None
    verification_status: str | None = None
    changed_files: list[Any] = Field(default_factory=list)
    created_at: Any = None
    completed_at: Any = None
    arguments: Any = None
    result: Any = None


class AgentRunRecord(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    tenant_id: str
    user_id: str | None = None
    agent_id: str | None = None
    knowledge_base_id: str | None = None
    question: str
    status: str
    answer: str
    error: str
    created_at: Any = None
    updated_at: Any = None
    conversation_id: str | None = None
    allowed_tools: Any = None
    max_risk_level: str
    parent_run_id: str | None = None
    delegation_depth: int
    sandbox_profile: str
    project_id: str | None = None
    agent_version_id: str | None = None
    definition_snapshot: Any = None
    permission_mode: str
    resume_count: int
    approval_count: int
    resume_owner: str | None = None
    resume_lease_expires_at: Any = None
    lease_generation: int
    verification_summary: str | None = None
    schedule_id: str | None = None
    root_run_id: str | None = None
    delegation_step_id: str | None = None
    child_sequence: int
    capability_snapshot_json: Any = None
    task_id: str | None = None
    device_id: str | None = None
    worktree_id: str | None = None
    files_scope: Any = None


class AgentRunDetail(AgentRunRecord):
    steps: list[AgentRunStep] = Field(default_factory=list)


class AgentRunListItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    question: str
    status: str
    created_at: Any = None
    updated_at: Any = None
    conversation_id: str | None = None
    agent_id: str | None = None
    knowledge_base_id: str | None = None
    permission_mode: str
    agent_name: str | None = None
    knowledge_base_name: str | None = None
    step_count: int
    model: str | None = None
    model_profile_name: str | None = None
    model_provider_name: str | None = None


class FileScopeAuditEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    agent_run_id: str | None = None
    task_id: str | None = None
    worktree_id: str | None = None
    device_id: str | None = None
    operation: str
    normalized_path: str
    decision: str
    rejection_reason: str
    created_at: Any = None


class AgentConversationSummary(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    title: str
    knowledge_base_id: str | None = None
    knowledge_base_name: str | None = None
    created_at: Any = None
    updated_at: Any = None
    last_message: str | None = None
    last_role: str | None = None
    message_count: int


class AgentMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    run_id: str | None = None
    role: str
    content: str
    citations_json: Any = None
    citations: list[dict[str, Any]] = Field(default_factory=list)
    created_at: Any = None


class AgentConversationDetail(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    knowledge_base_id: str | None = None
    title: str
    created_at: Any = None
    updated_at: Any = None
    messages: list[AgentMessage] = Field(default_factory=list)


@router.get("/api/agent/tools", response_model=AgentBuiltinToolsResponse, response_model_exclude_unset=True)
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
    # KG-12：Agent 通过同一套 Graph Query / ACL 查询企业图谱，不直连数据库。
    for kg_name in sorted(KG_TOOL_NAMES):
        registry.register(
            kg_name, KG_TOOL_DESCRIPTIONS[kg_name], lambda **_: None, KG_TOOL_SCHEMAS[kg_name],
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
    from services.agent_runtime.tools.browser.schemas import TOOL_DESCRIPTIONS, TOOL_SCHEMAS

    for browser_name in sorted(BROWSER_TOOL_NAMES):
        registry.register(
            browser_name,
            TOOL_DESCRIPTIONS[browser_name],
            lambda **_: None,
            TOOL_SCHEMAS[browser_name],
            requires_approval=browser_name == "web_browser_interact",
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


@router.get("/api/tool-registry", response_model=list[AgentToolRegistryEntry], response_model_exclude_unset=True)
def list_tool_registry(auth=Depends(current_user), db=Depends(get_db)):
    tools = db.execute(
        "SELECT id,name,version,description,input_schema_json,transport,server_id,enabled,risk_level,created_at "
        "FROM tool_definitions WHERE tenant_id=? ORDER BY name,version DESC", (auth["tenant"],)
    ).fetchall()
    return [{**dict(tool), "input_schema": json.loads(tool["input_schema_json"])} for tool in tools]


@router.get("/api/agents", response_model=list[AgentSummary], response_model_exclude_unset=True)
def list_agents(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT id,name,description,status,max_steps,is_builtin,created_at "
        "FROM agent_definitions WHERE tenant_id=? ORDER BY is_builtin DESC, created_at",
        (auth["tenant"],),
    ).fetchall()
    return [dict(row) for row in rows]


@router.get("/api/agents/{agent_id}/config", response_model=AgentConfig, response_model_exclude_unset=True)
def get_agent_config(agent_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Current mutable configuration plus the latest immutable version."""
    row = db.execute(
        "SELECT a.id,a.name,a.description,a.max_steps,a.status,a.harness_id,a.model_profile_id,"
        "a.system_prompt,a.is_builtin,h.name AS harness_name,p.name AS model_profile_name "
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
        "is_builtin": bool(row["is_builtin"]),
        "agent_version_id": latest["id"] if latest else None,
        "agent_version": int(latest["version"]) if latest else 0,
        "version_created_at": latest["created_at"] if latest else None,
    }


@router.get("/api/agents/{agent_id}/versions", response_model=list[AgentVersion], response_model_exclude_unset=True)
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


@router.post(
    "/api/agents/{agent_id}/versions/{version_id}/release",
    status_code=201,
    response_model=AgentVersionReleased,
    response_model_exclude_unset=True,
)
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


@router.get(
    "/api/agents/{agent_id}/versions/{version_a}/diff/{version_b}",
    response_model=AgentVersionDiff,
    response_model_exclude_unset=True,
)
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


@router.post(
    "/api/agents/{agent_id}/versions/{version_id}/rollback",
    status_code=201,
    response_model=AgentVersionRollback,
    response_model_exclude_unset=True,
)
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


@router.get("/api/agents/directory", response_model=list[AgentDirectoryEntry], response_model_exclude_unset=True)
def agent_directory(auth=Depends(current_user), db=Depends(get_db)):
    """Employee-facing directory: what each Agent can do and when it last ran.

    Kept separate from /api/agents so the admin tool-binding view stays a
    configuration concern while this one answers "谁的活该派给谁".
    """
    rows = db.execute(
        "SELECT a.id,a.name,a.description,a.status,a.max_steps,a.is_builtin,a.created_at,"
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


@router.post("/api/agents", status_code=201, response_model=AgentCreated, response_model_exclude_unset=True)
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


@router.patch("/api/agents/{agent_id}", response_model=AgentUpdated, response_model_exclude_unset=True)
def update_agent(
    agent_id: str,
    body: AgentUpdateRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Update the definition; a changed config produces a new immutable version."""
    require_admin(db, auth)
    agent = db.execute(
        "SELECT id,is_builtin FROM agent_definitions WHERE id=? AND tenant_id=?",
        (agent_id, auth["tenant"]),
    ).fetchone()
    if not agent:
        raise HTTPException(404, "Agent not found")
    if agent["is_builtin"]:
        raise HTTPException(403, "内置 Agent 只读，请先复制为自定义 Agent 再修改")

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


@router.put(
    "/api/agents/{agent_id}/tools/{tool_id}",
    response_model=AgentToolBindingResult,
    response_model_exclude_unset=True,
)
def bind_agent_tool(agent_id: str, tool_id: str, body: AgentToolBindingRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    agent = db.execute("SELECT id,is_builtin FROM agent_definitions WHERE id=? AND tenant_id=?", (agent_id, auth["tenant"])).fetchone()
    tool = db.execute("SELECT id FROM tool_definitions WHERE id=? AND tenant_id=? AND enabled=TRUE", (tool_id, auth["tenant"])).fetchone()
    if not agent or not tool:
        raise HTTPException(404, "Agent or tool not found")
    if agent["is_builtin"]:
        raise HTTPException(403, "内置 Agent 只读，请先复制为自定义 Agent 再修改")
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


@router.post(
    "/api/agents/{agent_id}/duplicate",
    status_code=201,
    response_model=AgentDuplicated,
    response_model_exclude_unset=True,
)
def duplicate_agent(agent_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Copy an Agent definition into an editable custom Agent.

    Builtin presets are read-only, so customising one starts here: prompt,
    step budget, model/harness binding and tool bindings are copied.
    """
    require_admin(db, auth)
    source = db.execute(
        "SELECT id,name,description,max_steps,system_prompt,harness_id,model_profile_id "
        "FROM agent_definitions WHERE id=? AND tenant_id=?",
        (agent_id, auth["tenant"]),
    ).fetchone()
    if not source:
        raise HTTPException(404, "Agent not found")
    new_id = str(uuid.uuid4())
    try:
        db.execute(
            "INSERT INTO agent_definitions(id,tenant_id,created_by,name,description,max_steps,"
            "system_prompt,harness_id,model_profile_id,is_builtin) "
            "VALUES(?,?,?,?,?,?,?,?,?,FALSE)",
            (
                new_id, auth["tenant"], auth["sub"],
                f"{source['name']} (copy {new_id[:6]})",
                source["description"], source["max_steps"], source["system_prompt"],
                source["harness_id"], source["model_profile_id"],
            ),
        )
        bindings = db.execute(
            "SELECT tool_id,enabled,requires_approval FROM agent_tool_bindings "
            "WHERE tenant_id=? AND agent_id=?",
            (auth["tenant"], agent_id),
        ).fetchall()
        for binding in bindings:
            db.execute(
                "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT (agent_id,tool_id) DO NOTHING",
                (
                    str(uuid.uuid4()), auth["tenant"], new_id, binding["tool_id"],
                    binding["enabled"], binding["requires_approval"],
                ),
            )
        version = ensure_agent_version(db, auth["tenant"], new_id, auth["sub"])
        audit(db, auth, "agent.duplicate", "agent", new_id, {"source_agent_id": agent_id})
        db.commit()
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "Agent name already exists") from None
        raise
    return {
        "id": new_id,
        "source_agent_id": agent_id,
        "agent_version_id": version["id"] if version else None,
        "version": version["version"] if version else 0,
    }


@router.get("/api/tools", response_model=list[AgentTenantTool], response_model_exclude_unset=True)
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


@router.get("/api/agents/{agent_id}/skills", response_model=list[AgentSkillBinding], response_model_exclude_unset=True)
def list_agent_skills(agent_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """绑定到 Agent 的技能清单（G4）：带钉定版本。"""
    rows = db.execute(
        "SELECT b.skill_id,b.version,b.enabled,s.name,s.description,s.version AS head_version "
        "FROM agent_skill_bindings b "
        "JOIN skill_definitions s ON s.id=b.skill_id AND s.tenant_id=b.tenant_id "
        "WHERE b.agent_id=? AND b.tenant_id=? ORDER BY s.name",
        (agent_id, auth["tenant"]),
    ).fetchall()
    return [
        {
            "skill_id": str(row["skill_id"]),
            "name": str(row["name"]),
            "description": str(row["description"] or ""),
            "version": int(row["version"] or 1),
            "head_version": int(row["head_version"] or 1),
            "enabled": bool(row["enabled"]),
        }
        for row in rows
    ]


@router.put(
    "/api/agents/{agent_id}/skills/{skill_id}",
    response_model=AgentSkillBound,
    response_model_exclude_unset=True,
)
def bind_agent_skill(agent_id: str, skill_id: str, body: dict, auth=Depends(current_user), db=Depends(get_db)):
    """绑定/更新一个 Agent 技能（version 可钉定历史版本；enabled=false 解绑保留记录）。"""
    require_admin(db, auth)
    agent = db.execute(
        "SELECT id,is_builtin FROM agent_definitions WHERE id=? AND tenant_id=?",
        (agent_id, auth["tenant"]),
    ).fetchone()
    skill = db.execute(
        "SELECT id,version FROM skill_definitions WHERE id=? AND tenant_id=?",
        (skill_id, auth["tenant"]),
    ).fetchone()
    if not agent or not skill:
        raise HTTPException(404, "Agent or skill not found")
    if agent["is_builtin"]:
        raise HTTPException(403, "内置 Agent 只读，请先复制为自定义 Agent 再修改")
    try:
        version = int(body.get("version") or skill["version"] or 1)
    except (TypeError, ValueError):
        raise HTTPException(422, "version must be an integer")
    if version < 1:
        raise HTTPException(422, "version must be >= 1")
    enabled = bool(body.get("enabled", True))
    existing = db.execute(
        "SELECT id FROM agent_skill_bindings WHERE tenant_id=? AND agent_id=? AND skill_id=?",
        (auth["tenant"], agent_id, skill_id),
    ).fetchone()
    if existing:
        db.execute(
            "UPDATE agent_skill_bindings SET enabled=?,version=? WHERE id=? AND tenant_id=?",
            (enabled, version, existing["id"], auth["tenant"]),
        )
    else:
        db.execute(
            "INSERT INTO agent_skill_bindings(id,tenant_id,agent_id,skill_id,version,enabled,created_by) "
            "VALUES(?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), auth["tenant"], agent_id, skill_id, version, enabled, auth["sub"]),
        )
    audit(db, auth, "agent.skill.binding", "agent", agent_id,
          {"skill_id": skill_id, "version": version, "enabled": enabled})
    db.commit()
    return {"agent_id": agent_id, "skill_id": skill_id, "version": version, "enabled": enabled}


@router.get("/api/agents/{agent_id}/tools", response_model=list[AgentTool], response_model_exclude_unset=True)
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


@router.get("/api/tool-executions", response_model=list[ToolExecutionRecord], response_model_exclude_unset=True)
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


@router.get(
    "/api/tool-approvals/{approval_id}/diff",
    response_model=AgentWorkspaceWriteDiff,
    response_model_exclude_unset=True,
)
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


@router.get("/api/tool-approvals", response_model=list[AgentToolApproval], response_model_exclude_unset=True)
def list_tool_approvals(auth=Depends(current_user), db=Depends(get_db)):
    """Approval inbox with requester/approver, execution and Feishu delivery state."""
    require_admin(db, auth)
    rows = db.execute(
        _APPROVAL_SELECT + "WHERE a.tenant_id=? ORDER BY a.created_at DESC LIMIT 500",
        (auth["tenant"],),
    ).fetchall()
    return [_approval_payload(row) for row in rows]


@router.get(
    "/api/tool-approvals/{approval_id}",
    response_model=AgentToolApproval,
    response_model_exclude_unset=True,
)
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


@router.post(
    "/api/tool-approvals/{approval_id}/decision",
    response_model=AgentToolApprovalDecision,
    response_model_exclude_unset=True,
)
async def decide_tool_approval(approval_id: str, body: ToolApprovalDecisionRequest, background_tasks: BackgroundTasks, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    approval = db.execute("SELECT a.*,e.id AS execution_id,e.run_id,e.step_id,e.agent_id,e.tool_id,e.tool_name,e.arguments_json,e.tenant_id AS execution_tenant,t.transport,t.remote_name,t.version,t.input_schema_json,t.name AS tool_definition_name,s.endpoint_url,s.auth_env,s.protocol_version FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id LEFT JOIN tool_definitions t ON t.id=e.tool_id LEFT JOIN mcp_servers s ON s.id=t.server_id WHERE a.id=? AND a.tenant_id=?", (approval_id, auth["tenant"])).fetchone()
    if not approval:
        raise HTTPException(404, "Approval request not found")
    if approval["status"] != "pending":
        raise HTTPException(409, "Approval has already been resolved")
    # HARNESS-06: an external Harness is still blocked on this tool_response.
    # The decision endpoint records the human decision but must not execute the
    # write or resume the Run: the waiting broker owns that transition, so an
    # approved step cannot run twice and a cancelled Run cannot be revived.
    harness_approval = is_harness_step(approval["step_id"])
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
        if approval["run_id"] and not harness_approval:
            if approval["step_id"]:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error='Approval expired before a decision',completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND step_id=?",
                    (approval["run_id"], approval["step_id"]),
                )
            else:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error='Approval expired before a decision',completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                    (approval["run_id"], approval["tool_name"]),
                )
            db.execute(
                "UPDATE agent_runs SET status='failed',error='Approval expired before a decision',updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                (approval["run_id"], auth["tenant"]),
            )
        db.commit()
        if approval["run_id"] and not harness_approval:
            append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "step_finished", "step_id": str(approval["step_id"] or ""),
                 "tool": approval["tool_name"], "status": "failed", "duration_ms": 0,
                 "error": "Approval expired before a decision"},
                created_by=auth["sub"],
            )
            append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "run", "run_id": str(approval["run_id"]), "status": "failed",
                 "error": "Approval expired before a decision"},
                created_by=auth["sub"],
            )
        raise HTTPException(410, "Approval request has expired")
    if harness_approval:
        # Record only the decision. The external Run is blocked inside the
        # broker, which re-verifies the binding and performs the approved write
        # exactly once after observing the committed status below.
        if body.decision == "rejected":
            changed = db.execute(
                "UPDATE tool_approvals SET status='rejected',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='pending'",
                (auth["sub"], body.reason, approval_id, auth["tenant"]),
            ).rowcount
            if changed != 1:
                db.rollback()
                raise HTTPException(409, "Approval has already been resolved")
            db.execute(
                "UPDATE tool_executions SET status='rejected',error=?,completed_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND status='waiting_approval'",
                (body.reason, approval["execution_id"]),
            )
            audit(db, auth, "tool.approval.rejected", "tool_execution", approval["execution_id"],
                  {"approval_id": approval_id, "reason": body.reason, "source": "external_harness"})
            db.commit()
            return {"approval_id": approval_id, "status": "rejected", "pending_execution": False}
        changed = db.execute(
            "UPDATE tool_approvals SET status='approved',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='pending'",
            (auth["sub"], body.reason, approval_id, auth["tenant"]),
        ).rowcount
        if changed != 1:
            db.rollback()
            raise HTTPException(409, "Approval has already been resolved")
        db.execute(
            "UPDATE tool_executions SET status='approved' WHERE id=? AND status='waiting_approval'",
            (approval["execution_id"],),
        )
        audit(db, auth, "tool.approval.approved", "tool_execution", approval["execution_id"],
              {"approval_id": approval_id, "source": "external_harness"})
        db.commit()
        return {"approval_id": approval_id, "status": "approved", "pending_execution": True}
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
        # 拒绝是终态：没有 Temporal 时也要把运行和步骤一起收尾，不能让它挂在
        # waiting_approval 上等一个已经不可能到来的批准。
        if approval["run_id"]:
            if approval["step_id"]:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND step_id=? AND status='waiting_approval'",
                    (body.reason or "已拒绝这次工具调用", approval["run_id"], approval["step_id"]),
                )
            else:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                    (body.reason or "已拒绝这次工具调用", approval["run_id"], approval["tool_name"]),
                )
            db.execute(
                "UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                (body.reason or "已拒绝这次工具调用", approval["run_id"], auth["tenant"]),
            )
        audit(db, auth, "tool.approval.rejected", "tool_execution", approval["execution_id"], {"approval_id": approval_id, "reason": body.reason})
        db.commit()
        if approval["run_id"]:
            append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "step_finished", "step_id": str(approval["step_id"] or ""),
                 "tool": approval["tool_name"], "status": "failed", "duration_ms": 0,
                 "error": body.reason or "已拒绝这次工具调用"},
                created_by=auth["sub"],
            )
            append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "run", "run_id": str(approval["run_id"]), "status": "failed",
                 "error": body.reason or "已拒绝这次工具调用"},
                created_by=auth["sub"],
            )
        return {"approval_id": approval_id, "status": "rejected"}
    # Claim the approval before calling a potentially side-effecting remote MCP
    # tool. A second callback must never dispatch the same operation twice.
    changed = db.execute("UPDATE tool_approvals SET status='approved',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (auth["sub"], body.reason, approval_id)).rowcount
    if changed != 1:
        db.rollback()
        raise HTTPException(409, "Approval has already been resolved")
    db.execute("UPDATE tool_executions SET status='running' WHERE id=? AND status='waiting_approval'", (approval["execution_id"],))
    db.commit()
    tool_started = time.monotonic()
    try:
        arguments = json.loads(approval["arguments_json"])
        if approval["transport"] == "mcp":
            # The approval path must use the same gateway as the runtime path:
            # otherwise an approved call would skip schema validation, the
            # circuit breaker and the audited tool version.
            # 远程 MCP 调用是同步 HTTP：放到线程池，别让一次慢端点占住事件循环。
            result = (
                await run_in_threadpool(
                    dispatch_remote_tool,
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
                )
            )["result"]
        elif approval["transport"] == "device":
            # 审批只决定"允许执行"；真正跑在用户机器上的仍是设备自己。
            from services.agent_runtime.device_catalog import route_for_tool

            route = await run_in_threadpool(route_for_tool, db, auth["tenant"], str(approval["tool_id"]))
            result = await run_in_threadpool(
                call_device_tool,
                auth["tenant"], approval["tool_name"], arguments,
                run_id=approval["execution_id"],
                device_id=route.get("device_id") if route else None,
                route=route,
            )
        elif approval["tool_name"] == KNOWLEDGE_SEARCH:
            await run_in_threadpool(owned_kb, db, auth["tenant"], arguments["knowledge_base_id"])
            result = await run_in_threadpool(
                knowledge_rag_answer,
                db, auth["tenant"], arguments["knowledge_base_id"], arguments["query"],
                int(arguments.get("limit", 5)), auth["sub"], str(approval["agent_id"]),
            )
        else:
            raise RuntimeError("Tool transport is not available")
    except Exception as error:
        duration_ms = max(0, int((time.monotonic() - tool_started) * 1000))
        db.rollback()
        db.execute("UPDATE tool_executions SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], approval["execution_id"]))
        if approval["run_id"]:
            if approval["step_id"]:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND step_id=?",
                    (str(error)[:1000], approval["run_id"], approval["step_id"]),
                )
            else:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                    (str(error)[:1000], approval["run_id"], approval["tool_name"]),
                )
            db.execute(
                "UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                (str(error)[:1000], approval["run_id"], auth["tenant"]),
            )
        audit(db, auth, "tool.approval.execution_failed", "tool_execution", approval["execution_id"], {"approval_id": approval_id})
        db.commit()
        if approval["run_id"]:
            append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "step_finished", "step_id": str(approval["step_id"] or ""),
                 "tool": approval["tool_name"], "status": "failed", "duration_ms": duration_ms,
                 "error": str(error)[:1000]},
                created_by=auth["sub"],
            )
            append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "run", "run_id": str(approval["run_id"]), "status": "failed",
                 "error": str(error)[:1000]},
                created_by=auth["sub"],
            )
        raise HTTPException(502, "Approved tool execution failed") from error
    if approval["transport"] == "device":
        # 没有 Temporal 时由 API 直接执行已批准的设备调用：同样要进变更审阅。
        try:
            from services.agent_runtime.changes import record_device_result

            record_device_result(
                db, auth["tenant"],
                approval["run_id"] if approval["run_id"] else None,
                auth["sub"], approval["tool_name"], result,
            )
        except Exception:
            import logging

            logging.getLogger("ipx.api").warning(
                "could not record device change set", exc_info=True,
            )
    encoded = json.dumps(result, ensure_ascii=False, default=str)
    duration_ms = max(0, int((time.monotonic() - tool_started) * 1000))
    # 审计主表脱敏（G14）；agent_run_steps 是运行数据，保留原文供后续步骤使用。
    db.execute("UPDATE tool_executions SET status='completed',result_json=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (json.dumps(redact_json(result), ensure_ascii=False, default=str), approval["execution_id"]))
    if approval["run_id"]:
        # 批准只放行被卡住的那一步：把结果写回步骤和幂等账本，然后让运行循环
        # 继续；后续步骤仍会独立过审批门，不会被这次批准批量放行。
        if approval["step_id"]:
            record_completed_call(
                db, auth["tenant"], str(approval["run_id"]), str(approval["step_id"]),
                approval["tool_name"], arguments, result,
            )
            db.execute(
                "UPDATE agent_run_steps SET status='completed',result_json=?,error='',completed_at=CURRENT_TIMESTAMP "
                "WHERE run_id=? AND step_id=?",
                (encoded, approval["run_id"], approval["step_id"]),
            )
        else:
            db.execute(
                "UPDATE agent_run_steps SET status='completed',result_json=?,error='',completed_at=CURRENT_TIMESTAMP "
                "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                (encoded, approval["run_id"], approval["tool_name"]),
            )
        resume_owner = _new_resume_owner("resume")
        claimed = db.execute(
            "UPDATE agent_runs SET status='running',error='',resume_owner=?,resume_lease_expires_at=?,"
            "lease_generation=lease_generation+1,updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='waiting_approval' RETURNING lease_generation",
            (resume_owner, datetime.now(UTC) + RESUME_LEASE, approval["run_id"], auth["tenant"]),
        ).fetchone()
        lease_generation = int(claimed["lease_generation"]) if claimed else None
    audit(db, auth, "tool.approval.approved", "tool_execution", approval["execution_id"], {"approval_id": approval_id})
    if approval["run_id"]:
        audit(db, auth, "agent.run.resumed", "agent_run", str(approval["run_id"]), {"approval_id": approval_id})
    db.commit()
    if approval["run_id"]:
        append_run_event(
            auth["tenant"], str(approval["run_id"]),
            {"type": "step_finished", "step_id": str(approval["step_id"] or ""),
             "tool": approval["tool_name"], "status": "completed", "duration_ms": duration_ms,
             "result_summary": tool_result_summary(result)},
            created_by=auth["sub"],
        )
        background_tasks.add_task(
            resume_run_in_background, auth["tenant"], str(approval["requested_by"]),
            str(approval["run_id"]), resume_owner, lease_generation,
        )
    return {"approval_id": approval_id, "status": "approved", "result": result}


@router.post("/api/internal/agent/runs/{run_id}/resume", status_code=202)
def internal_resume_agent_run(
    run_id: str,
    background_tasks: BackgroundTasks,
    request: Request,
    tenant_id: str = Query(min_length=1),
):
    """审批完成后由 approval-worker 调用，把控制权交回主运行循环。

    这条路径只续跑一次；被卡住的那一步已经由 ``finish_approval`` 执行并写回
    账本，后续步骤仍会各自经过审批门，批准不会批量放行。

    内部调用没有用户 JWT：用内部 HMAC 签名把 ``tenant_id`` 与路径里的
    ``run_id`` 绑定在一起，再按签名租户开连接。只校验一个全服务共享的常量
    令牌时，任何持有该令牌的进程都能换一个租户名去续跑别处的运行。
    """
    from services.api.database import connect
    from services.api.internal_auth import (
        InternalAuthError,
        authorize_service,
        authorize_tenant,
        begin_verification,
        claim_nonce,
    )

    path = f"/api/internal/agent/runs/{run_id}/resume"
    try:
        signed_tenant, nonce, context = begin_verification(
            "POST", path, tenant_id=tenant_id, body=b"", headers=request.headers,
        )
        authorize_tenant(signed_tenant, tenant_id)
        authorize_service(context)
    except InternalAuthError as error:
        raise HTTPException(403, "forbidden") from error
    db = connect(signed_tenant)
    try:
        try:
            # 一次性 nonce：同一个恢复请求被重放时直接拒绝。
            claim_nonce(db, tenant_id=signed_tenant, method="POST", path=path, nonce=nonce)
        except InternalAuthError as error:
            raise HTTPException(403, "forbidden") from error
        row = db.execute(
            "SELECT tenant_id,user_id,status FROM agent_runs WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Run not found")
        owner = _new_resume_owner("resume")
        # 原子地抢占恢复权：只有第一次调用能把 waiting_approval 改成 running。
        # 抢占同时写入租约与 generation，API 崩溃后由看门狗补偿，旧 owner 的
        # 写入也会因为 generation 不匹配而被拒绝。
        claimed = db.execute(
            "UPDATE agent_runs SET status='running',answer='',error='',resume_owner=?,"
            "resume_lease_expires_at=?,lease_generation=lease_generation+1,updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='waiting_approval' RETURNING lease_generation",
            (owner, datetime.now(UTC) + RESUME_LEASE, run_id, tenant_id),
        ).fetchone()
        if not claimed:
            db.rollback()
            current = db.execute(
                "SELECT status FROM agent_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id),
            ).fetchone()
            status = str(current["status"]) if current else ""
            if status == "running":
                # 另一次恢复已经接管：对调用方是幂等成功，不制造可重试错误。
                return JSONResponse(status_code=200, content={
                    "run_id": run_id, "status": "already_resuming",
                    "accepted": True, "already_resuming": True,
                })
            # 终态（失败/取消/完成）没有可续跑的工作，也不该让 Temporal 重试。
            return JSONResponse(status_code=200, content={
                "run_id": run_id, "status": status or "missing",
                "accepted": False, "already_resuming": False,
            })
        generation = int(claimed["lease_generation"])
        db.execute(
            "UPDATE execution_runs SET status='running',completed_at=NULL WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()
    background_tasks.add_task(
        resume_run_in_background, str(row["tenant_id"]), str(row["user_id"]), run_id, owner, generation,
    )
    return {
        "run_id": run_id, "status": "resuming", "accepted": True, "already_resuming": False,
    }


def _new_resume_owner(prefix: str) -> str:
    return f"{prefix}:{uuid.uuid4().hex[:12]}"


async def resume_lease_watchdog(interval: float = RESUME_LEASE_SWEEP_SECONDS) -> None:
    """定期补偿“抢占成功后进程死了”的运行。

    原子抢占只保证不会并发恢复；它不保证抢占者能跑完。租约过期说明执行者
    已经沉默，看门狗按幂等账本重新续跑（已完成步骤不会重放），或者把运行
    落到明确的 failed。
    """
    while True:
        try:
            await asyncio.sleep(interval)
            await _sweep_expired_resumes()
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.getLogger("ipx.agent").exception("resume lease sweep failed")


async def _sweep_expired_resumes() -> int:
    from services.api.database import connect

    cutoff = datetime.now(UTC)

    def tenant_ids() -> list[str]:
        admin = connect()
        try:
            return [str(row["id"]) for row in admin.execute("SELECT id FROM tenants").fetchall()]
        finally:
            admin.close()

    def expired_runs(tenant_id: str) -> list:
        db = connect(tenant_id)
        try:
            return db.execute(
                "SELECT id,user_id,resume_owner,resume_count FROM agent_runs "
                "WHERE tenant_id=? AND status='running' AND resume_owner IS NOT NULL "
                "AND resume_lease_expires_at IS NOT NULL AND resume_lease_expires_at < ?",
                (tenant_id, cutoff),
            ).fetchall()
        finally:
            db.close()

    # 看门狗是常驻协程：查询放到线程池，别让一轮扫描占住事件循环。
    tenants = await run_in_threadpool(tenant_ids)
    swept = 0
    for tenant_id in tenants:
        rows = await run_in_threadpool(expired_runs, tenant_id)
        for row in rows:
            try:
                await _recover_expired_resume(tenant_id, row)
                swept += 1
            except Exception:
                logging.getLogger("ipx.agent").exception(
                    "could not recover expired resume for run %s", row["id"],
                )
    return swept


async def _recover_expired_resume(tenant_id: str, row) -> None:
    from services.api.database import connect

    run_id = str(row["id"])
    user_id = str(row["user_id"])

    def claim() -> tuple[str, int] | None:
        db = connect(tenant_id)
        try:
            if int(row["resume_count"] or 0) >= MAX_RESUME_ROUNDS:
                _fail_expired_resume(
                    db, tenant_id, run_id, user_id,
                    "本次运行在审批门上的恢复次数已达上限，请重新发起任务",
                )
                return None
            if uncertain_calls(db, tenant_id, run_id):
                _fail_expired_resume(
                    db, tenant_id, run_id, user_id,
                    "恢复中断且上一次工具调用的结果不确定，需人工核对后再继续",
                )
                return None
            owner = _new_resume_owner("watchdog")
            claimed = db.execute(
                "UPDATE agent_runs SET resume_owner=?,resume_lease_expires_at=?,"
                "lease_generation=lease_generation+1,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='running' AND resume_owner=? "
                "AND resume_lease_expires_at < ? RETURNING lease_generation",
                (owner, datetime.now(UTC) + RESUME_LEASE, run_id, tenant_id,
                 row["resume_owner"], datetime.now(UTC)),
            ).fetchone()
            if not claimed:
                return None
            generation = int(claimed["lease_generation"])
            db.commit()
            return owner, generation
        finally:
            db.close()

    claimed_lease = await run_in_threadpool(claim)
    if claimed_lease is None:
        return
    owner, generation = claimed_lease
    append_run_event(
        tenant_id, run_id,
        {"type": "run", "run_id": run_id, "status": "running", "resumed_by": "watchdog"},
        created_by=user_id,
    )
    asyncio.create_task(resume_run_in_background(tenant_id, user_id, run_id, owner, generation))


def _fail_expired_resume(db, tenant_id: str, run_id: str, user_id: str, message: str) -> None:
    db.execute(
        "UPDATE agent_runs SET status='failed',error=?,resume_owner=NULL,resume_lease_expires_at=NULL,"
        "updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=?",
        (message, run_id, tenant_id),
    )
    db.execute(
        "UPDATE execution_runs SET status='failed',completed_at=now() WHERE id=? AND tenant_id=?",
        (run_id, tenant_id),
    )
    db.commit()
    append_run_event(
        tenant_id, run_id, {"type": "error", "detail": message}, created_by=user_id,
    )


@router.get("/api/model-usage", response_model=ModelUsageReport, response_model_exclude_unset=True)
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


#: ``execute_agent_run`` 的实现体已搬到 ``services.agent_runtime.run.execute``。
#: 这个门面保留原有的导入路径与签名；委托前把 ``AGENT_LATE_BOUND_NAMES`` 在本模块
#: 当前的绑定同步给 run 模块，使 ``monkeypatch.setattr(agent, ...)`` 的替换继续生效。
#: 模块导入时不访问 run 模块的任何属性：先导入 run 包时它可能还没有初始化完。
async def execute_agent_run(
    kb_id: str | None,
    body: QueryRequest,
    auth,
    db,
    existing_run_id: str | None = None,
    queue_only: bool = False,
    tool_policy: dict | None = None,
    parent_run_id: str | None = None,
    schedule_id: str | None = None,
    delegation_depth: int = 0,
    sandbox_profile: str = "standard",
    root_run_id: str | None = None,
    delegation_step_id: str | None = None,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    resume: bool = False,
    resume_approval_id: str | None = None,
    resume_owner: str | None = None,
    lease_generation: int | None = None,
    run_id_override: str | None = None,
    inherited_files_scope: dict | None = None,
):
    """Run one Agent turn（实现体在 ``services.agent_runtime.run.execute``）。

    搬迁前本函数在 agent.py 的模块命名空间里解析 ``assemble_run_plugins`` /
    ``get_chat_client`` / ``audit``，现有测试用 ``monkeypatch.setattr(agent, ...)``
    替换它们；这里在委托前同步当前绑定，替换语义与搬迁前一致。
    """
    for _name in _agent_run_execute.AGENT_LATE_BOUND_NAMES:
        setattr(_agent_run_execute, _name, globals()[_name])
    return await _agent_run_execute.execute_agent_run(
        kb_id=kb_id,
        body=body,
        auth=auth,
        db=db,
        existing_run_id=existing_run_id,
        queue_only=queue_only,
        tool_policy=tool_policy,
        parent_run_id=parent_run_id,
        schedule_id=schedule_id,
        delegation_depth=delegation_depth,
        sandbox_profile=sandbox_profile,
        root_run_id=root_run_id,
        delegation_step_id=delegation_step_id,
        on_event=on_event,
        resume=resume,
        resume_approval_id=resume_approval_id,
        resume_owner=resume_owner,
        lease_generation=lease_generation,
        run_id_override=run_id_override,
        inherited_files_scope=inherited_files_scope,
    )


@router.post("/api/knowledge-bases/{kb_id}/agent", response_model=AgentRunResult, response_model_exclude_unset=True)
async def run_agent(kb_id: str, body: QueryRequest, auth=Depends(current_user), db=Depends(get_db)):
    return await execute_agent_run(kb_id, body, auth, db)


@router.post("/api/agent/chat", response_model=AgentRunResult, response_model_exclude_unset=True)
async def chat_without_knowledge_base(body: QueryRequest, auth=Depends(current_user), db=Depends(get_db)):
    """不绑定知识库的 Agent 对话。

    桌面工作区的 Computer Use / 本地工具场景不需要知识库：此时检索类工具会被
    过滤掉，其余已绑定的工具（设备工具、工作区、命令执行等）照常规划与审批。
    """
    return await execute_agent_run(None, body, auth, db)


@router.post("/api/agent/runs", status_code=201, response_model=AgentRunResult, response_model_exclude_unset=True)
async def create_agent_run(body: AgentRunRequest, auth=Depends(current_user), db=Depends(get_db)):
    query = QueryRequest(
        question=body.question, limit=body.limit,
        conversation_id=body.conversation_id, agent_id=body.agent_id,
        project_id=body.project_id, permission_mode=body.permission_mode,
        model_profile_id=body.model_profile_id,
        skill_selection=body.skill_selection,
        capability_context=body.capability_context,
    )
    policy = {"allowed_tools": body.allowed_tools, "max_risk_level": body.max_risk_level}
    temporal_address = os.getenv("IPX_TEMPORAL_ADDRESS", "").strip()
    if not temporal_address:
        return await execute_agent_run(
            body.knowledge_base_id, query, auth, db, tool_policy=policy,
            schedule_id=body.schedule_id,
        )
    queued = await execute_agent_run(
        body.knowledge_base_id, query, auth, db, queue_only=True, tool_policy=policy,
        schedule_id=body.schedule_id,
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


@router.post("/api/agent/runs/{run_id}/resume", response_model=AgentRunResult, response_model_exclude_unset=True)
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


@router.post("/api/agent/runs/{run_id}/cancel", response_model=AgentRunStatus, response_model_exclude_unset=True)
def cancel_agent_run(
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


@router.post("/api/agent/runs/{run_id}/retry", response_model=AgentRunStatus, response_model_exclude_unset=True)
def retry_agent_run(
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


@router.get(
    "/api/agent/runs/{run_id}/tool-executions",
    response_model=AgentRunToolExecutions,
    response_model_exclude_unset=True,
)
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


@router.post(
    "/api/agent/runs/{run_id}/tool-executions/{execution_id}/reconcile",
    response_model=AgentToolReconciliationResult,
    response_model_exclude_unset=True,
)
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


async def resume_run_in_background(
    tenant_id: str, user_id: str, run_id: str,
    resume_owner: str | None = None, lease_generation: int | None = None,
) -> None:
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
            resume=True,
            resume_owner=resume_owner,
            lease_generation=lease_generation,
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
            logging.getLogger("ipx.agent").exception(
                "could not write failure status for run %s", run_id,
            )
        try:
            append_run_event(
                tenant_id, run_id, {"type": "error", "detail": detail}, created_by=user_id,
            )
        except Exception:
            logging.getLogger("ipx.agent").exception(
                "could not append failure event for run %s", run_id,
            )
    finally:
        db.close()


@router.post(
    "/api/agent/questions/{question_id}/answer",
    response_model=AgentQuestionAnswered,
    response_model_exclude_unset=True,
)
def answer_agent_question(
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


@router.get(
    "/api/agent/runs/{run_id}/question",
    response_model=AgentRunQuestionResponse,
    response_model_exclude_unset=True,
)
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


@router.get("/api/agent/runs/{run_id}", response_model=AgentRunDetail, response_model_exclude_unset=True)
def get_agent_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    run = db.execute("SELECT * FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=?", (run_id, auth["tenant"], auth["sub"])).fetchone()
    if not run:
        raise HTTPException(404, "Agent run not found")
    steps = db.execute(
        "SELECT step_index,step_id,tool_name,status,arguments_json,result_json,error,"
        "purpose,verification_status,changed_files,created_at,completed_at "
        "FROM agent_run_steps WHERE run_id=? ORDER BY step_index",
        (run_id,),
    ).fetchall()
    rendered_steps = []
    for step in steps:
        item = dict(step)
        item["arguments"] = json.loads(step["arguments_json"])
        item["result"] = json.loads(step["result_json"])
        changed = item.get("changed_files")
        if isinstance(changed, str):
            try:
                changed = json.loads(changed)
            except ValueError:
                changed = []
        item["changed_files"] = changed if isinstance(changed, list) else []
        rendered_steps.append(item)
    return {**dict(run), "steps": rendered_steps}


@router.get(
    "/api/agent/runs/{run_id}/files-scope-audit",
    response_model=list[FileScopeAuditEntry],
    response_model_exclude_unset=True,
)
def get_agent_run_files_scope_audit(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    run = db.execute(
        "SELECT id,user_id FROM agent_runs WHERE id=? AND tenant_id=?",
        (run_id, auth["tenant"]),
    ).fetchone()
    if not run:
        raise HTTPException(404, "Agent run not found")
    if str(run["user_id"]) != str(auth["sub"]) and not is_admin(db, auth):
        raise HTTPException(404, "Agent run not found")
    rows = db.execute(
        "SELECT agent_run_id,task_id,worktree_id,device_id,operation,normalized_path,"
        "decision,rejection_reason,created_at FROM file_scope_audit "
        "WHERE tenant_id=? AND agent_run_id=? ORDER BY created_at,id",
        (auth["tenant"], run_id),
    ).fetchall()
    return [dict(row) for row in rows]


@router.get("/api/agent/runs", response_model=list[AgentRunListItem], response_model_exclude_unset=True)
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


@router.get(
    "/api/agent/conversations",
    response_model=list[AgentConversationSummary],
    response_model_exclude_unset=True,
)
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


@router.get(
    "/api/agent/conversations/{conversation_id}",
    response_model=AgentConversationDetail,
    response_model_exclude_unset=True,
)
def get_agent_conversation(conversation_id: str, auth=Depends(current_user), db=Depends(get_db)):
    conversation = db.execute("SELECT id,knowledge_base_id,title,created_at,updated_at FROM agent_conversations WHERE id=? AND tenant_id=? AND user_id=?", (conversation_id, auth["tenant"], auth["sub"])).fetchone()
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    messages = db.execute("SELECT id,run_id,role,content,citations_json,created_at FROM agent_messages WHERE conversation_id=? ORDER BY sequence_no", (conversation_id,)).fetchall()
    return {**dict(conversation), "messages": [{**dict(message), "citations": json.loads(message["citations_json"])} for message in messages]}


@router.delete("/api/agent/conversations/{conversation_id}")
def delete_agent_conversation(conversation_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """永久删除当前用户的一条历史对话。

    ``agent_messages`` 与归属该会话的 ``agent_runs`` 通过外键级联清理。
    其他用户的会话在这里不可见，统一返回 404，避免暴露会话是否存在。
    """
    conversation = db.execute(
        "SELECT id,title FROM agent_conversations WHERE id=? AND tenant_id=? AND user_id=?",
        (conversation_id, auth["tenant"], auth["sub"]),
    ).fetchone()
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    db.execute(
        "DELETE FROM agent_conversations WHERE id=? AND tenant_id=? AND user_id=?",
        (conversation_id, auth["tenant"], auth["sub"]),
    )
    audit(db, auth, "agent.conversation.delete", "agent_conversation", conversation_id,
          {"title": conversation["title"]})
    db.commit()
    return {"id": conversation_id, "deleted": True}

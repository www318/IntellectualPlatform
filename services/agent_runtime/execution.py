"""The executor that performs one planned step.

It is the only place that knows how a tool is actually reached:

* a **remote** tool goes through the MCP Gateway, which validates the
  arguments, enforces the circuit breaker and writes the audited execution row
* a **builtin** tool is executed in process
* a tool that **requires an approval** is refused before it is called, so the
  run pauses instead of silently performing a privileged action
"""
from __future__ import annotations

import inspect
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from services.agent_runtime.approval_gate import needs_approval, snapshot_digest
from services.agent_runtime.orchestrator import PlanStep, StepExecutor, TransientToolError
from services.agent_runtime.remote_mcp import RemoteMcpError
from services.agent_runtime.durable import idempotency_key

#: How long a paused run may wait for a decision before the approval expires.
APPROVAL_TTL = timedelta(minutes=10)

#: Execution sandbox defaults. A run is budgeted rather than unlimited, and a
#: single tool result may not blow up the run row, the answer or the audit log.
DEFAULT_MAX_TOOL_CALLS = 12
DEFAULT_MAX_RESULT_BYTES = 262144


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(minimum, value)


def payload_size(result: Any) -> int:
    """The serialized size of a tool result, used by the result budget."""
    try:
        return len(json.dumps(result, ensure_ascii=False, default=str).encode("utf-8"))
    except (TypeError, ValueError):
        return len(str(result).encode("utf-8"))


def open_tool_approval(db, tenant_id: str, identity: dict[str, str], row, arguments: dict, run_id: str | None = None) -> str | None:
    """Record the approval a paused step is waiting for.

    Returns the approval id, or ``None`` when the tenant has no second
    administrator: a run may not approve itself, so without a peer the step
    simply stays blocked.
    """
    approver = db.execute(
        "SELECT u.id FROM users u "
        "JOIN user_roles ur ON ur.user_id=u.id AND ur.tenant_id=u.tenant_id "
        "JOIN roles r ON r.id=ur.role_id AND r.tenant_id=u.tenant_id "
        "WHERE u.tenant_id=? AND r.name='admin' AND u.id<>? "
        "ORDER BY u.created_at, u.id LIMIT 1",
        (tenant_id, identity.get("user_id", "")),
    ).fetchone()
    if not approver:
        return None
    execution_id, approval_id = str(uuid.uuid4()), str(uuid.uuid4())
    requested_by = identity.get("user_id", "")
    agent_id = identity.get("agent_id", "")
    expires_at = (datetime.now(UTC) + APPROVAL_TTL).isoformat()
    db.execute(
        "INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,run_id,tool_name,status,arguments_json) "
        "VALUES(?,?,?,?,?,?,?,'waiting_approval',?)",
        (execution_id, tenant_id, agent_id, row["id"], requested_by, run_id, row["name"],
         json.dumps(arguments, ensure_ascii=False, default=str)),
    )
    db.execute(
        "INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,approver_user_id,expires_at,arguments_sha256) "
        "VALUES(?,?,?,?,?,?,?)",
        (approval_id, tenant_id, execution_id, requested_by, approver["id"], expires_at,
         snapshot_digest(tenant_id, requested_by, agent_id, row["id"], row["name"], arguments)),
    )
    db.commit()
    return approval_id


def _tool_row(db, tenant_id: str, name: str):
    return db.execute(
        "SELECT t.*,s.endpoint_url,s.auth_env,s.protocol_version FROM tool_definitions t "
        "LEFT JOIN mcp_servers s ON s.id=t.server_id "
        "WHERE t.tenant_id=? AND t.name=? AND t.enabled=TRUE ORDER BY t.created_at DESC",
        (tenant_id, name),
    ).fetchone()


def make_executor(
    db,
    tenant_id: str,
    identity: dict[str, str],
    secret: str,
    run_id: str | None = None,
    builtin_handler=None,
) -> StepExecutor:
    """Build the executor used by the orchestrator.

    @param db the open database connection
    @param tenant_id the tenant the run belongs to
    @param identity the signed identity of the caller
    @param secret the internal HMAC secret
    @param run_id the Agent run, used to correlate the execution rows
    @param builtin_handler optional callable for builtin tools (may be async)
    """
    max_calls = _env_int("IPX_RUN_MAX_TOOL_CALLS", DEFAULT_MAX_TOOL_CALLS)
    max_result_bytes = _env_int("IPX_TOOL_MAX_RESULT_BYTES", DEFAULT_MAX_RESULT_BYTES, minimum=1024)
    calls = 0

    async def execute(step: PlanStep, arguments: dict[str, Any]) -> Any:
        nonlocal calls
        from services.agent_runtime.mcp_gateway import call_remote_tool as call_endpoint_tool

        calls += 1
        if calls > max_calls:
            raise TransientToolError(
                f"tool call budget of {max_calls} is exhausted", "budget_exceeded",
            )

        row = _tool_row(db, tenant_id, step.tool)
        if row is None:
            raise TransientToolError(f"tool {step.tool} is not available to this tenant", "not_found")

        binding = db.execute(
            "SELECT b.requires_approval FROM agent_tool_bindings b "
            "JOIN agent_definitions a ON a.id=b.agent_id AND a.tenant_id=b.tenant_id "
            "WHERE b.agent_id=? AND b.tenant_id=? AND b.tool_id=? AND b.enabled=TRUE",
            (identity.get("agent_id", ""), tenant_id, row["id"]),
        ).fetchone()
        requires_approval = bool(binding["requires_approval"]) if binding else False
        if needs_approval(row["risk_level"], requires_approval):
            # The approval gate is not bypassable: the run pauses, and the
            # pending approval is recorded so a human can act on it.
            approval_id = open_tool_approval(db, tenant_id, identity, row, arguments, run_id)
            raise TransientToolError(
                f"tool {step.tool} requires an approved execution grant",
                "approval_required",
                approval_id=approval_id,
            )

        if row["transport"] == "mcp" and row["server_id"]:
            outcome = call_endpoint_tool(
                db, tenant_id, row["id"], arguments,
                {**identity, "idempotency_key": idempotency_key(tenant_id, run_id, step.step_id)} if run_id else identity,
                secret, run_id
            )
            result = outcome["result"]
        elif builtin_handler is not None:
            result = builtin_handler(step.tool, arguments)
            if inspect.isawaitable(result):
                result = await result
        else:
            raise TransientToolError(f"tool {step.tool} has no executable transport", "not_found")

        if payload_size(result) > max_result_bytes:
            raise TransientToolError(
                f"tool result exceeds the {max_result_bytes} byte budget", "result_too_large",
            )
        return result

    return execute


def builtin_knowledge_search(db, tenant_id: str, kb_id: str, limit: int, user_id: str | None = None):
    """The builtin knowledge search, used when no MCP server is configured."""
    from services.api.document_acl import filter_visible_hits
    from services.api.hybrid_retrieval import retrieve
    from services.model_gateway.answer import generate_answer

    def handler(tool_name: str, arguments: dict[str, Any]) -> Any:
        from services.api import context_facts

        question = arguments.get("question") or arguments.get("query") or ""
        hits = retrieve(db, tenant_id, kb_id, question, limit)
        hits = filter_visible_hits(db, tenant_id, user_id, hits)
        facts = context_facts.answer_facts(db, tenant_id, user_id, question)
        return generate_answer(db, tenant_id, question, hits, facts=facts)

    return handler


def result_to_answer(result: Any) -> str:
    """Flatten a tool result into the answer text of the run."""
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        if isinstance(result.get("answer"), str):
            return result["answer"]
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            for key in ("report", "summary", "text"):
                if isinstance(structured.get(key), str):
                    return structured[key]
        content = result.get("content")
        if isinstance(content, list):
            texts = [entry.get("text") for entry in content if isinstance(entry, dict) and entry.get("text")]
            if texts:
                return "\n".join(texts)
        return json.dumps(result, ensure_ascii=False, default=str)
    return str(result)


def result_to_citations(result: Any) -> list[Any]:
    """Extract the citations of a tool result, if it carries any."""
    if isinstance(result, dict) and isinstance(result.get("citations"), list):
        return result["citations"]
    return []

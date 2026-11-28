"""The executor that performs one planned step.

It is the only place that knows how a tool is actually reached:

* a **remote** tool goes through the MCP Gateway, which validates the
  arguments, enforces the circuit breaker and writes the audited execution row
* a **builtin** tool is executed in process
* a tool that **requires an approval** is refused before it is called, so the
  run pauses instead of silently performing a privileged action
"""
from __future__ import annotations

import json
from typing import Any

from services.agent_runtime.approval_gate import needs_approval
from services.agent_runtime.orchestrator import PlanStep, StepExecutor, TransientToolError
from services.agent_runtime.remote_mcp import RemoteMcpError
from services.agent_runtime.durable import idempotency_key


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
    @param builtin_handler optional callable for builtin tools
    """

    async def execute(step: PlanStep, arguments: dict[str, Any]) -> Any:
        from services.agent_runtime.mcp_gateway import call_remote_tool as call_endpoint_tool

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
            # The approval gate is not bypassable: the run pauses and the
            # approval workflow takes over.
            raise TransientToolError(
                f"tool {step.tool} requires an approved execution grant", "approval_required"
            )

        if row["transport"] == "mcp" and row["server_id"]:
            outcome = call_endpoint_tool(
                db, tenant_id, row["id"], arguments,
                {**identity, "idempotency_key": idempotency_key(tenant_id, run_id, step.step_id)} if run_id else identity,
                secret, run_id
            )
            return outcome["result"]

        if builtin_handler is not None:
            return builtin_handler(step.tool, arguments)

        raise TransientToolError(f"tool {step.tool} has no executable transport", "not_found")

    return execute


def builtin_knowledge_search(db, tenant_id: str, kb_id: str, limit: int):
    """The builtin knowledge search, used when no MCP server is configured."""
    from services.api.retrieval import answer, search

    def handler(tool_name: str, arguments: dict[str, Any]) -> Any:
        question = arguments.get("question") or arguments.get("query") or ""
        documents = [
            dict(row)
            for row in db.execute(
                "SELECT id,filename,content FROM documents WHERE knowledge_base_id=? AND tenant_id=? AND status='indexed'",
                (kb_id, tenant_id),
            ).fetchall()
        ]
        hits = search(question, documents, limit)
        return {"answer": answer(question, hits), "citations": hits}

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

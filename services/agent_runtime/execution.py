"""The executor that performs one planned step.

It is the only place that knows how a tool is actually reached:

* a **remote** tool goes through the MCP Gateway, which validates the
  arguments, enforces the circuit breaker and writes the audited execution row
* a **device** tool is forwarded through the device gateway and runs on the
  user's own machine; it is never executed by the server
* a **builtin** tool is executed in process
* a tool that **requires an approval** is refused before it is called, so the
  run pauses instead of silently performing a privileged action
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from packages.plugin_runtime import PluginRuntime
from services.agent_runtime.approval_gate import (
    is_self_approvable_device_tool,
    needs_approval,
    snapshot_digest,
)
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

    Returns the approval id, or ``None`` when no administrator can decide it.
    Most tools require a second administrator; device commands are the explicit
    exception because the product path is the same person confirming their own
    computer action on the phone.
    """
    requested_by = identity.get("user_id", "")
    is_device_command = is_self_approvable_device_tool(row["name"], row["transport"])
    if is_device_command:
        approver = db.execute(
            "SELECT u.id FROM users u "
            "JOIN user_roles ur ON ur.user_id=u.id AND ur.tenant_id=u.tenant_id "
            "JOIN roles r ON r.id=ur.role_id AND r.tenant_id=u.tenant_id "
            "WHERE u.tenant_id=? AND r.name='admin' AND u.id=? LIMIT 1",
            (tenant_id, requested_by),
        ).fetchone()
    else:
        approver = db.execute(
            "SELECT u.id FROM users u "
            "JOIN user_roles ur ON ur.user_id=u.id AND ur.tenant_id=u.tenant_id "
            "JOIN roles r ON r.id=ur.role_id AND r.tenant_id=u.tenant_id "
            "WHERE u.tenant_id=? AND r.name='admin' AND u.id<>? "
            "ORDER BY u.created_at, u.id LIMIT 1",
            (tenant_id, requested_by),
        ).fetchone()
    if not approver:
        return None
    execution_id, approval_id = str(uuid.uuid4()), str(uuid.uuid4())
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
    try:
        from services.api.push import notify_approval_created

        notify_approval_created(
            db,
            tenant_id=str(tenant_id),
            user_id=str(approver["id"]),
            approval_id=approval_id,
            tool_name=str(row["name"]),
            risk_level=str(row["risk_level"]) if row["risk_level"] else None,
        )
    except Exception:
        # A notification must never turn a queued approval into a failed step.
        pass
    return approval_id


def _tool_row(db, tenant_id: str, name: str):
    return db.execute(
        "SELECT t.*,s.endpoint_url,s.auth_env,s.protocol_version FROM tool_definitions t "
        "LEFT JOIN mcp_servers s ON s.id=t.server_id "
        "WHERE t.tenant_id=? AND t.name=? AND t.enabled=TRUE ORDER BY t.created_at DESC",
        (tenant_id, name),
    ).fetchone()


def _tool_action(risk_level: str, requires_approval: bool) -> str:
    """Map a tool call to the plugin hook action: side-effect-ish calls are
    ``execute``, the rest are ``read``. Mirrors ``GovernedToolRuntime``'s
    ``side_effects`` semantics without introducing a second source of truth."""
    return "execute" if (requires_approval or str(risk_level).upper() in {"HIGH", "CRITICAL"}) else "read"


def _record_plugin_observation(db, tenant_id: str, identity: dict, observation, tool: str) -> None:
    """Persist an ``observe`` hook to the audit stream (same table as everything
    else). The surrounding durable executor owns the commit."""
    from services.api.audit_log import record_event

    record_event(
        db,
        tenant_id=tenant_id,
        user_id=identity.get("user_id") or None,
        action="plugin.observe",
        resource_type="plugin",
        resource_id=observation.plugin_key,
        details={"event": observation.event, "tool": tool, "message": observation.message},
    )


def make_executor(
    db,
    tenant_id: str,
    identity: dict[str, str],
    secret: str,
    run_id: str | None = None,
    builtin_handler=None,
    permission_mode: str = "default",
    plugins: PluginRuntime | None = None,
    question_handler=None,
) -> StepExecutor:
    """Build the executor used by the orchestrator.

    @param db the open database connection
    @param tenant_id the tenant the run belongs to
    @param identity the signed identity of the caller
    @param secret the internal HMAC secret
    @param run_id the Agent run, used to correlate the execution rows
    @param builtin_handler optional callable for builtin tools (may be async)
    @param permission_mode how strictly the approval gate applies; ``read_only``
        also refuses non-LOW tools before they reach the gate
    @param plugins the declarative plugin runtime; its hooks run after the
        approval gate and before the transport dispatch (pre) and after a
        successful dispatch (post)
    @param question_handler optional callable for ``ask_user``; it either
        returns the answer recorded for this step or raises
        ``TransientToolError(..., "question_required")`` to pause the run
    """
    mode = (permission_mode or "default").strip().lower()
    if mode not in {"default", "auto", "read_only"}:
        raise ValueError(f"Unknown permission mode: {permission_mode}")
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
        if mode == "read_only" and (
            str(row["risk_level"]).upper() != "LOW" or requires_approval
        ):
            # 只读运行只允许低风险工具；在执行器层拒绝，避免上游过滤被绕过。
            raise TransientToolError("tool not allowed in read-only mode", "policy_denied")
        if needs_approval(row["risk_level"], requires_approval, mode):
            # The approval gate is not bypassable: the run pauses, and the
            # pending approval is recorded so a human can act on it.
            approval_id = open_tool_approval(db, tenant_id, identity, row, arguments, run_id)
            raise TransientToolError(
                f"tool {step.tool} requires an approved execution grant",
                "approval_required",
                approval_id=approval_id,
            )

        # Plugin L1：审批门之后、transport 分派之前，声明式 hook 可以拒绝或
        # 升级审批。deny 是 fail-closed 决策，不重试；require_approval 复用
        # 同一条审批门（暂停 + 落审批单）。
        action = _tool_action(row["risk_level"], requires_approval)
        if plugins is not None:
            pre = plugins.pre_invoke(tool=step.tool, action=action, arguments=arguments)
            if not pre.allowed:
                reasons = "; ".join(denial.message or denial.plugin_key for denial in pre.denials)
                raise TransientToolError(f"tool {step.tool} denied by plugin: {reasons}", "plugin_denied")
            if "human_approval_required" in pre.obligations:
                approval_id = open_tool_approval(db, tenant_id, identity, row, arguments, run_id)
                raise TransientToolError(
                    f"tool {step.tool} requires an approved execution grant (plugin)",
                    "approval_required",
                    approval_id=approval_id,
                )
            for observation in pre.observations:
                _record_plugin_observation(db, tenant_id, identity, observation, step.tool)

        if row["name"] == "ask_user":
            # A question is not a transport call: it pauses the run until the
            # user answers. The handler owns the question row and raises
            # ``question_required`` while no answer exists yet.
            if question_handler is None:
                raise TransientToolError("question handler is not configured", "not_found")
            result = await question_handler(step, arguments)
        elif row["transport"] == "mcp" and row["server_id"]:
            outcome = call_endpoint_tool(
                db, tenant_id, row["id"], arguments,
                {**identity, "idempotency_key": idempotency_key(tenant_id, run_id, step.step_id)} if run_id else identity,
                secret, run_id
            )
            result = outcome["result"]
        elif row["transport"] == "device":
            # 本地工具绝不能落到 builtin_handler 上：那会在服务端执行用户的文件操作。
            # 网关调用是同步 HTTP，放进线程以免卡住这一轮的事件循环。
            from services.agent_runtime.device_tools import DeviceError, call_device_tool

            # 设备期限必须严格小于这一步的总预算，否则先到的是编排器超时，
            # 失败原因会变成含糊的 "tool call timed out"。
            timeout_ms = max(1_000, int(step.timeout_seconds * 1000) - 500)
            try:
                result = await asyncio.to_thread(
                    call_device_tool, tenant_id, row["name"], arguments, timeout_ms, run_id,
                )
            except DeviceError as error:
                raise TransientToolError(str(error), "device_unavailable") from error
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
        if plugins is not None:
            post = plugins.post_invoke(tool=step.tool, action=action, arguments=arguments, output=result)
            for observation in post.observations:
                _record_plugin_observation(db, tenant_id, identity, observation, step.tool)
        return result

    return execute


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
        if "stdout" in result and "exit_code" in result:
            output = str(result.get("stdout") or "").strip()
            stderr = str(result.get("stderr") or "").strip()
            if stderr:
                output = f"{output}\n{stderr}".strip()
            return output or f"命令退出码 {result.get('exit_code')}"
        return json.dumps(result, ensure_ascii=False, default=str)
    return str(result)


def result_to_citations(result: Any) -> list[Any]:
    """Extract the citations of a tool result, if it carries any."""
    if isinstance(result, dict) and isinstance(result.get("citations"), list):
        return result["citations"]
    return []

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
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Iterable

from packages.plugin_runtime import PluginRuntime
from services.agent_runtime.approval_gate import (
    is_self_approvable_device_tool,
    needs_approval,
    snapshot_digest,
)
from services.agent_runtime.orchestrator import PlanStep, StepExecutor, TransientToolError
from services.agent_runtime.remote_mcp import RemoteMcpError
from services.agent_runtime.durable import idempotency_key
from services.agent_runtime.redaction import redact_json
from services.harness_kernel import (
    HookExecutionError,
    HookRunner,
    StepOutcome,
    ToolCallPayload,
    ToolResultPayload,
)

#: How long a paused run may wait for a decision before the approval expires.
APPROVAL_TTL = timedelta(minutes=10)

#: Execution sandbox defaults. A run is budgeted rather than unlimited, and a
#: single tool result may not blow up the run row, the answer or the audit log.
DEFAULT_MAX_TOOL_CALLS = 12
DEFAULT_MAX_RESULT_BYTES = 262144
# Browser control does not modify the local repository and has no file path to
# authorize against a Worktree scope. It is the only non-file device transport
# a Worktree-bound Browser QA run needs (in particular browser_task_* for the
# Browser QA -> Coder fix loop); computer_* and generic tools remain denied.
WORKTREE_SAFE_DEVICE_TOOLS = frozenset({
    "browser_click", "browser_fill", "browser_navigate", "browser_read_page",
    "browser_task_approve", "browser_task_cancel", "browser_task_create",
    "browser_task_get", "browser_task_get_result", "browser_task_list",
    "browser_task_pause", "browser_task_resume",
})
#: Artifact publishing only writes run-scoped metadata, never a repository
#: file. Browser QA must be able to publish its qa-verdict from a Worktree run
#: so the product fix loop can consume it.
WORKTREE_SAFE_BUILTIN_TOOLS = frozenset({"publish_artifact"})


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


def open_tool_approval(db, tenant_id: str, identity: dict[str, str], row, arguments: dict, run_id: str | None = None, step_id: str | None = None) -> str | None:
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
        "INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,run_id,step_id,tool_name,status,arguments_json) "
        "VALUES(?,?,?,?,?,?,?,?,'waiting_approval',?)",
        (execution_id, tenant_id, agent_id, row["id"], requested_by, run_id, step_id, row["name"],
         json.dumps(redact_json(arguments), ensure_ascii=False, default=str)),
    )
    if run_id:
        # 一次运行可以多次进出审批门；计数是运营侧观察审批摩擦的入口。
        db.execute(
            "UPDATE agent_runs SET approval_count=approval_count+1, updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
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
    delegate_handler=None,
    hooks: HookRunner | None = None,
    call_counter: dict[str, int] | None = None,
    execution_context: dict[str, Any] | None = None,
    approval_grant: dict[str, Any] | None = None,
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
    @param delegate_handler optional callable for ``delegate_to_agent``; it
        resolves the target Agent, creates an idempotent child run and returns
        that child's structured result. Delegation is not a transport call: it
        is a nested run, so it gets its own dispatch branch rather than falling
        through to ``builtin_handler``
    @param hooks kernel extension points; a decision there can only deny, and
        transformers run before the approval gate so the approved arguments
        are the ones that actually execute
    @param approval_grant HARNESS-06: a human decision already made for this
        exact Run/step/tool/argument snapshot. It is re-verified here and only
        skips the *pause*; plugin denies, scope checks and transports are
        unchanged.
    """
    mode = (permission_mode or "default").strip().lower()
    if mode not in {"default", "auto", "read_only"}:
        raise ValueError(f"Unknown permission mode: {permission_mode}")
    max_calls = _env_int("IPX_RUN_MAX_TOOL_CALLS", DEFAULT_MAX_TOOL_CALLS)
    max_result_bytes = _env_int("IPX_TOOL_MAX_RESULT_BYTES", DEFAULT_MAX_RESULT_BYTES, minimum=1024)
    budget_state = call_counter if call_counter is not None else {"calls": 0}

    async def execute(step: PlanStep, arguments: dict[str, Any]) -> Any:
        from services.agent_runtime.mcp_gateway import call_remote_tool as call_endpoint_tool

        budget_state["calls"] = int(budget_state.get("calls", 0)) + 1
        if budget_state["calls"] > max_calls:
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
        if hooks is not None:
            # Kernel hook 位于审批门之前：decision 只能进一步拒绝；transformer
            # 改写后的参数才是随后被审批、被分派的参数，不会出现“批 A 跑 B”。
            try:
                decided = await hooks.tool_before_execute(ToolCallPayload(
                    run_id=run_id or "", step_id=step.step_id, tool=step.tool,
                    arguments=arguments,
                ))
            except HookExecutionError as error:
                # fail-closed 扩展点出错时按确定性拒绝处理，避免重复重试。
                raise TransientToolError(
                    f"tool {step.tool} blocked by a failing hook: {error}",
                    "policy_denied",
                ) from error
            if not decided.allowed:
                reasons = "; ".join(
                    denial.reason or denial.hook for denial in decided.denials
                )
                raise TransientToolError(
                    f"tool {step.tool} denied by hook: {reasons}", "policy_denied",
                )
            if isinstance(decided.payload, ToolCallPayload):
                arguments = dict(decided.payload.arguments)
                step.arguments = dict(arguments)
        grant_verified = False
        if approval_grant is not None:
            from services.agent_runtime.harness_approval import verify_approval_grant

            grant_verified = verify_approval_grant(
                db, approval_grant,
                tenant_id=tenant_id, run_id=run_id or "", step_id=step.step_id,
                tool_name=step.tool, tool_id=str(row["id"]), identity=identity,
                arguments=arguments,
            )
        if needs_approval(row["risk_level"], requires_approval, mode) and not grant_verified:
            # The approval gate is not bypassable: the run pauses, and the
            # pending approval is recorded so a human can act on it.
            approval_id = open_tool_approval(db, tenant_id, identity, row, arguments, run_id, step.step_id)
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
            if "human_approval_required" in pre.obligations and not grant_verified:
                approval_id = open_tool_approval(db, tenant_id, identity, row, arguments, run_id, step.step_id)
                raise TransientToolError(
                    f"tool {step.tool} requires an approved execution grant (plugin)",
                    "approval_required",
                    approval_id=approval_id,
                )
            for observation in pre.observations:
                _record_plugin_observation(db, tenant_id, identity, observation, step.tool)

        if row["name"] == "delegate_to_agent":
            # 委派不是一次 transport 调用：它创建并运行一个受限子 Agent 运行，
            # 因此走自己的分支。handler 负责目标解析、策略校验、幂等子运行创建
            # 与结果回传；缺 handler 时直接拒绝，不能回落到 builtin_handler。
            if delegate_handler is None:
                raise TransientToolError(
                    "delegation handler is not configured", "not_found",
                )
            parameters = inspect.signature(delegate_handler).parameters
            if "db" in parameters or any(
                item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters.values()
            ):
                result = await delegate_handler(step, arguments, db=db)
            else:
                result = await delegate_handler(step, arguments)
        elif row["name"] == "ask_user":
            # A question is not a transport call: it pauses the run until the
            # user answers. The handler owns the question row and raises
            # ``question_required`` while no answer exists yet.
            if question_handler is None:
                raise TransientToolError("question handler is not configured", "not_found")
            parameters = inspect.signature(question_handler).parameters
            if "db" in parameters or any(
                item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters.values()
            ):
                result = await question_handler(step, arguments, db=db)
            else:
                # Preserve the original two-argument callback contract for
                # integrations that do not need the step-scoped connection.
                result = await question_handler(step, arguments)
        elif row["transport"] == "mcp" and row["server_id"]:
            run_context = execution_context or {}
            if run_context.get("requires_worktree"):
                from services.agent_runtime.files_scope import ScopeDecision, record_decision
                decision = ScopeDecision(
                    False, "", "Remote MCP tools cannot prove file effects are inside the bound Worktree",
                )
                record_decision(
                    db, tenant_id=tenant_id, run_id=run_id,
                    task_id=run_context.get("task_id"),
                    worktree_id=run_context.get("worktree_id"),
                    device_id=run_context.get("device_id"),
                    operation="remote_tool", decision=decision,
                )
                db.commit()
                raise TransientToolError(decision.reason, "files_scope_denied")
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
            from services.agent_runtime.device_catalog import route_for_tool

            run_context = execution_context or {}
            scoped_device_tools = {
                "local_read_file", "local_list_dir", "local_search_files",
                "local_write_file", "local_apply_patch", "local_run_command",
            }
            if (
                run_context.get("requires_worktree")
                and row["name"] not in scoped_device_tools
                and row["name"] not in WORKTREE_SAFE_DEVICE_TOOLS
            ):
                from services.agent_runtime.files_scope import ScopeDecision, record_decision
                decision = ScopeDecision(
                    False, "", "Device tool has no Worktree-aware file-scope adapter",
                )
                record_decision(
                    db, tenant_id=tenant_id, run_id=run_id,
                    task_id=run_context.get("task_id"),
                    worktree_id=run_context.get("worktree_id"),
                    device_id=run_context.get("device_id"),
                    operation="device_tool", decision=decision,
                )
                db.commit()
                raise TransientToolError(decision.reason, "files_scope_denied")
            # 目录工具必须带路由执行：服务端只登记过 (device, service, remote, revision)，
            # 设备侧再用 revision 做一次本地校验。
            route = route_for_tool(db, tenant_id, str(row["id"]))
            file_operations = {
                "local_read_file": "read", "local_list_dir": "read",
                "local_search_files": "read", "local_write_file": "write",
                "local_apply_patch": "write",
            }
            if row["name"] in file_operations or row["name"] == "local_run_command":
                scope = run_context.get("files_scope")
                if run_context.get("requires_worktree") and not run_context.get("worktree_id"):
                    from services.agent_runtime.files_scope import ScopeDecision, record_decision
                    decision = ScopeDecision(False, "", "Agent Run has no authorized Worktree")
                    record_decision(
                        db, tenant_id=tenant_id, run_id=run_id,
                        task_id=run_context.get("task_id"), worktree_id=None,
                        device_id=run_context.get("device_id"), operation=str(row["name"]),
                        decision=decision,
                    )
                    db.commit()
                    raise TransientToolError(decision.reason, "files_scope_denied")
                if scope is not None:
                    from services.agent_runtime.files_scope import ScopeDecision, authorize, record_decision
                    if row["name"] == "local_run_command":
                        decision = ScopeDecision(
                            False, "", "Shell commands are disabled for scoped Worktree runs",
                        )
                    else:
                        operation = "list" if row["name"] in {"local_list_dir", "local_search_files"} else file_operations[row["name"]]
                        decision = authorize(scope, str(arguments.get("path") or "."), operation)
                    record_decision(
                        db, tenant_id=tenant_id, run_id=run_id,
                        task_id=run_context.get("task_id"),
                        worktree_id=run_context.get("worktree_id"),
                        device_id=run_context.get("device_id"),
                        operation=str(row["name"]), decision=decision,
                    )
                    db.commit()
                    if not decision.allowed:
                        raise TransientToolError(
                            decision.reason or "file scope denied", "files_scope_denied",
                        )
            # 设备期限必须严格小于这一步的总预算，否则先到的是编排器超时，
            # 失败原因会变成含糊的 "tool call timed out"。
            timeout_ms = max(1_000, int(step.timeout_seconds * 1000) - 500)
            try:
                result = await asyncio.to_thread(
                    call_device_tool, tenant_id, row["name"], arguments, timeout_ms,
                    run_id, run_context.get("device_id") or (route.get("device_id") if route else None), route,
                    execution_context=run_context if run_context.get("worktree_id") else None,
                )
            except DeviceError as error:
                message = str(error)
                if "files_scope_denied:" in message and run_context.get("files_scope") is not None:
                    from services.agent_runtime.files_scope import (
                        ScopeDecision, authorize, record_decision,
                    )
                    operation = file_operations.get(row["name"], "write")
                    path_decision = authorize(
                        run_context["files_scope"],
                        str(arguments.get("path") or "."),
                        "list" if row["name"] in {"local_list_dir", "local_search_files"} else operation,
                    )
                    record_decision(
                        db, tenant_id=tenant_id, run_id=run_id,
                        task_id=run_context.get("task_id"),
                        worktree_id=run_context.get("worktree_id"),
                        device_id=run_context.get("device_id"), operation=str(row["name"]),
                        decision=ScopeDecision(False, path_decision.normalized_path,
                                                "device runtime rejected canonical path"),
                    )
                    db.commit()
                # 补丁匹配失败是工具给出的确定性结论（没有产生任何写入）：
                # 用独立 reason 让编排器不重试、让 durable 账本记录 REJECTED。
                if "patch_rejected" in message[:160]:
                    raise TransientToolError(message, "tool_rejected") from error
                raise TransientToolError(message, "device_unavailable") from error
            if isinstance(result, dict):
                scope = run_context.get("files_scope")
                if scope is not None and row["name"] in {"local_list_dir", "local_search_files"}:
                    from services.agent_runtime.files_scope import authorize
                    base = authorize(scope, str(arguments.get("path") or "."), "list").normalized_path
                    if row["name"] == "local_list_dir" and isinstance(result.get("entries"), list):
                        visible = []
                        for entry in result["entries"]:
                            name = str(entry.get("name") or "")
                            candidate = f"{base}/{name}" if base != "." else name
                            op = "list" if entry.get("kind") == "dir" else "read"
                            if authorize(scope, candidate, op).allowed:
                                visible.append(entry)
                        result["entries"] = visible
                        result["count"] = len(visible)
                    elif row["name"] == "local_search_files" and isinstance(result.get("results"), list):
                        result["results"] = [item for item in result["results"]
                            if authorize(scope, str(item.get("path") or ""), "read").allowed]
                # 文件已经写进用户磁盘 / 命令已经执行；审阅记录失败不能反过来
                # 把这次调用判成失败。
                try:
                    from services.agent_runtime.changes import record_device_result

                    changes = record_device_result(
                        db, tenant_id, run_id, identity.get("user_id"), row["name"], result,
                    )
                    if changes:
                        # 保留在结果里供步骤记录写 changed_files，而不是丢进模型观察。
                        result["changed_files"] = changes
                except Exception:
                    import logging

                    logging.getLogger("ipx.agent").warning(
                        "could not record device change set", exc_info=True,
                    )
                # BW-09-02：浏览器任务的预算用量由网关权威推送。推送是旁路：
                # 失败只记日志，绝不能让这次工具调用被判失败。
                if str(row["name"] or "").startswith("browser_task_"):
                    try:
                        from services.agent_runtime.browser_budget import (
                            publish_from_tool_result,
                        )

                        publish_from_tool_result(
                            db, tenant_id, row["name"], result,
                            device_id=route.get("device_id") if route else None,
                        )
                    except Exception:
                        import logging

                        logging.getLogger("ipx.agent").warning(
                            "could not push browser task budget", exc_info=True,
                        )
        elif builtin_handler is not None:
            run_context = execution_context or {}
            if (
                run_context.get("requires_worktree")
                and row["name"] not in WORKTREE_SAFE_BUILTIN_TOOLS
                and (
                    row["name"] in {"workspace_write", "workspace_read", "workspace_list"}
                    or str(row["name"]).startswith("browser_")
                )
            ):
                from services.agent_runtime.files_scope import ScopeDecision, record_decision
                decision = ScopeDecision(
                    False, "", "Builtin tool does not use the bound Worktree file-scope adapter",
                )
                record_decision(
                    db, tenant_id=tenant_id, run_id=run_id,
                    task_id=run_context.get("task_id"),
                    worktree_id=run_context.get("worktree_id"),
                    device_id=run_context.get("device_id"),
                    operation="builtin_tool", decision=decision,
                )
                db.commit()
                raise TransientToolError(decision.reason, "files_scope_denied")
            parameters = inspect.signature(builtin_handler).parameters
            if "db" in parameters or any(
                item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters.values()
            ):
                result = builtin_handler(step.tool, arguments, db=db)
            else:
                result = builtin_handler(step.tool, arguments)
            if inspect.isawaitable(result):
                result = await result
        else:
            raise TransientToolError(f"tool {step.tool} has no executable transport", "not_found")

        # G13：声明了 output_schema 的工具，返回不符合契约按失败处理（fail-closed），
        # 避免把畸形结果继续喂给模型。
        output_schema_raw = row["output_schema_json"] if "output_schema_json" in row.keys() else None
        if output_schema_raw:
            from services.agent_runtime.remote_mcp import validate_result

            try:
                validate_result(json.loads(output_schema_raw), result)
            except (ValueError, TypeError) as error:
                raise TransientToolError(
                    f"tool result violated its output_schema: {error}", "invalid_output",
                ) from error
        if payload_size(result) > max_result_bytes:
            raise TransientToolError(
                f"tool result exceeds the {max_result_bytes} byte budget", "result_too_large",
            )
        if hooks is not None:
            settled = await hooks.tool_after_execute(ToolResultPayload(
                run_id=run_id or "", step_id=step.step_id, tool=step.tool,
                arguments=arguments,
                outcome=StepOutcome(
                    step_id=step.step_id, tool=step.tool,
                    status="completed", result=result,
                ),
            ))
            if isinstance(settled.payload, ToolResultPayload):
                if settled.payload.outcome is not None:
                    result = settled.payload.outcome.result
        # Hook 可能改写结果，预算必须按最终要落库/回显的内容再校验一次。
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


_INLINE_CITATION = re.compile(
    r"[\[【]\s*(?:web|doc|source|file|citation|ref)[-_ ]?\d+\s*[\]】]",
    re.IGNORECASE,
)


def strip_citation_markers(text: str) -> str:
    """Remove raw citation ids such as ``[web-001]`` from answer text.

    Citations are delivered as structured objects and rendered as chips by the
    UI. When the model also writes them inline they read as noise and break
    paragraph flow, so the raw marker is dropped (the reference itself stays).
    """
    if not text:
        return text
    cleaned = _INLINE_CITATION.sub("", text)
    cleaned = re.sub(r"[ \t]+([，。；：、,.!?！？])", r"\1", cleaned)
    return cleaned


_TOOL_AVAILABILITY_DENIAL = re.compile(
    r"(?:"
    r"无法.{0,4}(?:调用|发起|使用|访问)(?:.{0,24}(?:工具|检索))?|"
    r"不能.{0,4}(?:调用|发起|使用|访问)(?:.{0,24}(?:工具|检索))?|"
    r"没有可(?:用|调用)的?.{0,24}工具|"
    r"当前(?:环境|会话).{0,16}(?:未提供|没有).{0,16}(?:工具|检索)|"
    r"未提供(?:了)?(?:该|此)?工具"
    r")"
)


def mentions_tool_availability_denial(text: str) -> bool:
    """Whether ``text`` claims a tool is unavailable (used to force re-synthesis)."""
    return bool(text) and bool(_TOOL_AVAILABILITY_DENIAL.search(text))


def strip_successful_tool_denials(text: str, executed_tools: Iterable[str]) -> str:
    """Remove sentences claiming tools are unavailable after successful execution.

    Tool-generated prose occasionally carries a stale disclaimer even though the
    execution receipt proves the tool ran. Keep this cleanup narrow to that
    contradictory availability language; other limitations remain untouched.
    """
    if not text or not executed_tools:
        return text
    lines: list[str] = []
    for line in text.splitlines():
        kept = [
            segment for segment in re.split(r"(?<=[。！？!?])", line)
            if segment.strip() and not _TOOL_AVAILABILITY_DENIAL.search(segment)
        ]
        cleaned = "".join(kept).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines).strip()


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
        # 网页搜索结果是结构化的命中列表：逐条摊平成可读文本，
        # 而不是把整段 JSON 直接当作回答展示。
        hits = result.get("results")
        if isinstance(hits, list) and hits:
            lines: list[str] = []
            for index, hit in enumerate(hits[:5], start=1):
                if not isinstance(hit, dict):
                    continue
                title = str(hit.get("title") or "").strip()
                url = str(hit.get("url") or "").strip()
                snippet = str(hit.get("snippet") or hit.get("content") or "").strip()
                lines.append(f"{index}. {title}\n{url}\n{snippet[:200]}".strip())
            if lines:
                return f"搜索到 {len(hits)} 条结果：\n\n" + "\n\n".join(lines)
        return json.dumps(result, ensure_ascii=False, default=str)
    return str(result)


def result_to_citations(result: Any) -> list[Any]:
    """Extract the citations of a tool result, if it carries any."""
    if isinstance(result, dict) and isinstance(result.get("citations"), list):
        return result["citations"]
    return []


def cited_step_results(steps, outcomes) -> list[tuple[PlanStep, StepOutcome, list[dict[str, Any]]]]:
    """Return successful tool receipts that contain structured citations."""
    cited: list[tuple[PlanStep, StepOutcome, list[dict[str, Any]]]] = []
    for step, outcome in zip(steps, outcomes):
        if outcome.status != "completed":
            continue
        citations = [item for item in result_to_citations(outcome.result) if isinstance(item, dict)]
        if citations:
            cited.append((step, outcome, citations))
    return cited


def citations_from_steps(steps, outcomes) -> list[dict[str, Any]]:
    """Merge citations from every successful step, preserving plan order."""
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for _, _, citations in cited_step_results(steps, outcomes):
        for citation in citations:
            document_id = citation.get("document_id")
            url = citation.get("url") or citation.get("source_url")
            if document_id:
                identity = json.dumps([
                    "document", document_id,
                    citation.get("chunk_index")
                    if citation.get("chunk_index") is not None
                    else citation.get("citation_index"),
                    citation.get("version_id"),
                ], ensure_ascii=False, default=str)
            elif url:
                identity = json.dumps(["url", str(url).strip()], ensure_ascii=False)
            else:
                identity = json.dumps(citation, ensure_ascii=False, sort_keys=True, default=str)
            if identity in seen:
                continue
            seen.add(identity)
            merged.append(citation)
    return merged


def preferred_answer_result(steps, outcomes) -> Any:
    """Prefer a successful cited receipt over later uncited/empty tool output."""
    cited = cited_step_results(steps, outcomes)
    if cited:
        return cited[-1][1].result
    completed = [outcome for outcome in outcomes if outcome.status == "completed"]
    return completed[-1].result if completed else None

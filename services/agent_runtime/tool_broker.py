"""HARNESS-05: controlled Tool Broker for external Harness requests.

The broker is an *adapter*, not a second permission system. It sits between the
``ipx-tool-proxy-v1`` channel and the existing ``execution.make_executor``
pipeline, so Tool Policy, agent bindings, approval gates and the Workspace
store keep deciding what may run.

HARNESS-05 deliberately opened a read-only closure only. HARNESS-06 keeps that
closure and adds exactly one write path, ``workspace_write``, which can only run
after a human approval bound to the Run, step, tool and argument snapshot. The
approval itself is owned by :mod:`services.agent_runtime.harness_approval`; the
broker never approves anything on its own.

``uncertain`` has no v1 wire status. It is reported as ``failed`` with
``tool_proxy.uncertain`` and ``retryable=false`` so a Harness can never mistake
an unknown side effect for a safe retry.
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping

from jsonschema import Draft202012Validator

from services.agent_runtime.harness_approval import (
    ApprovalOutcome,
    HarnessApprovalGate,
    harness_step_id,
)
from services.agent_runtime.orchestrator import TransientToolError
from services.agent_runtime.redaction import redact_json
from services.agent_runtime.tool_proxy import ToolError, ToolRequest, ToolResponse

MAX_REQUESTS_PER_RUN = 64
MAX_RESPONSE_BYTES = 256 * 1024
MAX_EXECUTION_MS = 120_000

#: The only non-writing tools the broker may dispatch.
READ_ONLY_TOOL_ALLOWLIST = frozenset({"workspace_read", "workspace_list", "knowledge_search"})

#: The only writing tool HARNESS-06 exposes. It always pauses for a human
#: decision and is validated against the Run's Files Scope before approval.
WRITE_TOOL_ALLOWLIST = frozenset({"workspace_write"})


@dataclass(frozen=True)
class BrokerRunContext:
    """Trusted server-side context for one Run.

    Never built from the Harness payload; ``ToolRequest`` rejects every one of
    these fields at the contract layer already.
    """

    tenant_id: str
    user_id: str
    agent_id: str
    run_id: str
    project_id: str = ""
    task_id: str = ""
    device_id: str = ""
    worktree_id: str = ""
    files_scope: Mapping[str, Any] | None = None
    allowed_tools: frozenset[str] = frozenset()
    permission_mode: str = "default"
    requires_worktree: bool = False
    #: Server-owned knowledge base of this Run. The Harness may echo it but can
    #: never widen or switch it; the broker overwrites the argument.
    knowledge_base_id: str = ""


@dataclass(frozen=True)
class ToolDefinitionSnapshot:
    """The registry facts the broker needs; resolved by the API layer."""

    name: str
    risk_level: str = ""
    transport: str = ""
    input_schema: Mapping[str, Any] | None = None
    requires_approval: bool = False
    bound: bool = True
    tool_id: str = ""


@dataclass(frozen=True)
class BrokerCall:
    """One dispatchable call, with the server-owned identity of the request."""

    request_id: str
    step_id: str
    tool_name: str
    arguments: dict[str, Any]
    approval_id: str = ""


@dataclass(frozen=True)
class BrokerDecision:
    allowed: bool
    code: str = ""
    reason: str = ""
    approval_required: bool = False
    definition: ToolDefinitionSnapshot | None = None


Executor = Callable[[BrokerCall], Awaitable[Any]]
ToolResolver = Callable[[str], ToolDefinitionSnapshot | None]


def _size(value: Any) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))
    except (TypeError, ValueError):
        return MAX_RESPONSE_BYTES + 1


class HarnessToolBroker:
    """Authorize and dispatch one Harness tool request at a time."""

    def __init__(
        self,
        *,
        context: BrokerRunContext,
        dispatch: Executor,
        resolve_tool: ToolResolver,
        enabled: bool = False,
        disabled_reason: str = "harness tool broker is disabled",
        max_requests: int = MAX_REQUESTS_PER_RUN,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        approval_gate: HarnessApprovalGate | None = None,
    ) -> None:
        self.context = context
        self._dispatch = dispatch
        self._resolve_tool = resolve_tool
        self.enabled = enabled
        self.disabled_reason = disabled_reason
        self.max_requests = max_requests
        self.max_response_bytes = max_response_bytes
        self._approval_gate = approval_gate
        self._seen: set[str] = set()
        self._closed = False

    def close(self) -> None:
        """Stop accepting requests; called when the Run is cancelled/ending."""
        self._closed = True

    async def handle_request(self, request: ToolRequest, *, isolated: bool) -> ToolResponse:
        started = time.monotonic()

        def respond(status: str, *, result: Any = None, error: ToolError | None = None,
                    cancelled: bool = False) -> ToolResponse:
            return ToolResponse(
                request_id=request.request_id,
                status=status,
                result=result,
                error=error,
                duration_ms=max(0, int((time.monotonic() - started) * 1000)),
                cancelled=cancelled,
            )

        if request.request_id in self._seen:
            return respond("denied", error=ToolError(
                "tool_proxy.duplicate_request", "重复的 request_id，未执行",
            ))
        if len(self._seen) >= self.max_requests:
            return respond("denied", error=ToolError(
                "tool_proxy.request_limit",
                f"单次 Run 最多 {self.max_requests} 个工具请求",
            ))
        self._seen.add(request.request_id)

        if self._closed:
            return respond("denied", error=ToolError(
                "tool_proxy.run_cancelled", "Run 已取消，不再接受工具请求",
            ))
        if request.cancelled:
            return respond("cancelled", error=ToolError(
                "tool_proxy.cancelled", "工具请求已取消",
            ), cancelled=True)
        if not self.enabled:
            return respond("denied", error=ToolError(
                "tool_proxy.not_enabled", self.disabled_reason[:1000],
            ))
        if not isolated:
            return respond("denied", error=ToolError(
                "tool_proxy.isolation_not_established",
                "本次 Run 未建立经确认的 OS 隔离，工具代理拒绝执行",
            ))

        arguments = self._server_arguments(request)
        decision = self._authorize(request, arguments)
        if not decision.allowed:
            return respond("denied", error=ToolError(decision.code, decision.reason[:1000]))

        call = BrokerCall(
            request_id=request.request_id,
            step_id=harness_step_id(self.context.run_id, request.request_id),
            tool_name=request.tool_name,
            arguments=arguments,
        )
        if decision.approval_required:
            if self._approval_gate is None:
                return respond("denied", error=ToolError(
                    "tool_proxy.approval_required",
                    f"工具 {request.tool_name} 需要人工审批，但审批门未接入",
                ))
            definition = decision.definition
            outcome = await self._approval_gate.request(
                step_id=call.step_id,
                tool_id=definition.tool_id if definition else "",
                tool_name=request.tool_name,
                transport=definition.transport if definition else "",
                risk_level=definition.risk_level if definition else "",
                arguments=call.arguments,
            )
            if not outcome.granted:
                return respond(
                    "denied" if outcome.code != "tool_proxy.run_cancelled" else "cancelled",
                    error=ToolError(outcome.code, outcome.reason[:1000]),
                    cancelled=outcome.code == "tool_proxy.run_cancelled",
                )
            call = BrokerCall(
                request_id=call.request_id, step_id=call.step_id,
                tool_name=call.tool_name, arguments=call.arguments,
                approval_id=outcome.approval_id,
            )

        try:
            result = await asyncio.wait_for(
                self._dispatch(call),
                timeout=min(request.timeout_ms, MAX_EXECUTION_MS) / 1000,
            )
        except asyncio.TimeoutError:
            self._complete_approval(call, "uncertain", error="tool execution timed out")
            return respond("timed_out", error=ToolError(
                "tool_proxy.execution_timeout",
                f"工具执行超过 {min(request.timeout_ms, MAX_EXECUTION_MS)}ms",
            ))
        except TransientToolError as error:
            self._complete_approval(
                call, "uncertain" if error.reason == "uncertain" else "failed", error=str(error),
            )
            return self._transient_failure(error, respond)
        except asyncio.CancelledError:
            self._complete_approval(call, "uncertain", error="tool execution was cancelled")
            raise
        except Exception:
            # Never leak a stack trace or internal identifiers to the Harness.
            self._complete_approval(call, "failed", error="tool execution failed")
            return respond("failed", error=ToolError(
                "tool_proxy.execution_failed", "工具执行失败",
            ))

        self._complete_approval(call, "completed", result=result)
        clean = redact_json(result)
        if _size(clean) > self.max_response_bytes:
            return respond("failed", error=ToolError(
                "tool_proxy.result_too_large",
                f"工具结果超过 {self.max_response_bytes} 字节上限",
            ))
        return respond("succeeded", result=clean)

    # ------------------------------------------------------------------
    # Authorization

    def _server_arguments(self, request: ToolRequest) -> dict[str, Any]:
        """Overlay server-owned values the Harness is not allowed to choose.

        ``knowledge_search`` is bound to the Run's knowledge base. A missing
        value is filled in; a conflicting value is preserved so ``_authorize``
        can deny it instead of silently widening the scope.
        """
        arguments = dict(request.arguments)
        if request.tool_name == "knowledge_search" and self.context.knowledge_base_id:
            requested = str(arguments.get("knowledge_base_id") or "")
            if not requested:
                arguments["knowledge_base_id"] = self.context.knowledge_base_id
        return arguments

    def _authorize(self, request: ToolRequest, arguments: dict[str, Any]) -> BrokerDecision:
        name = request.tool_name
        is_write = name in WRITE_TOOL_ALLOWLIST
        if is_write:
            if (self.context.permission_mode or "").strip().lower() == "read_only":
                return BrokerDecision(
                    False, "tool_proxy.policy_denied", "只读运行不允许写工具",
                )
            if self.context.requires_worktree:
                # The builtin workspace writer cannot prove its effects stay
                # inside a bound Worktree, so a Worktree-scoped Run is refused
                # before a human is ever asked to approve it.
                return BrokerDecision(
                    False, "tool_proxy.files_scope_denied",
                    "绑定 Worktree 的运行不能使用内置 workspace_write；请使用经 Worktree 适配的写入工具",
                )
            scope = self.context.files_scope
            if scope is not None:
                from services.agent_runtime.files_scope import authorize

                scope_decision = authorize(scope, str(arguments.get("path") or ""), "write")
                if not scope_decision.allowed:
                    return BrokerDecision(
                        False, "tool_proxy.files_scope_denied",
                        scope_decision.reason or "写入路径不在 Files Scope 内",
                    )
        elif name not in READ_ONLY_TOOL_ALLOWLIST:
            return BrokerDecision(
                False, "tool_proxy.tool_not_allowed",
                f"工具 {name} 不在 HARNESS-06 允许的只读或写白名单内",
            )
        if name == "knowledge_search":
            if not self.context.knowledge_base_id:
                return BrokerDecision(
                    False, "tool_proxy.tool_not_found",
                    "knowledge_search 需要一个已绑定到本次 Run 的知识库",
                )
            requested = str(arguments.get("knowledge_base_id") or "")
            if requested != self.context.knowledge_base_id:
                return BrokerDecision(
                    False, "tool_proxy.policy_denied",
                    "knowledge_search 的知识库必须与本次 Run 的绑定一致",
                )
        if self.context.allowed_tools and name not in self.context.allowed_tools:
            return BrokerDecision(
                False, "tool_proxy.tool_not_bound",
                f"工具 {name} 未被本次 Run 的 Agent 授权",
            )
        definition = self._resolve_tool(name)
        if definition is None:
            return BrokerDecision(
                False, "tool_proxy.tool_not_found", f"工具 {name} 不存在或未启用",
            )
        if not definition.bound:
            return BrokerDecision(
                False, "tool_proxy.tool_not_bound", f"工具 {name} 未绑定到本次 Run 的 Agent",
            )
        if str(definition.risk_level).upper() != "LOW":
            return BrokerDecision(
                False, "tool_proxy.tool_not_allowed",
                f"工具 {name} 的风险级别不是 LOW",
            )
        if definition.transport != "builtin":
            return BrokerDecision(
                False, "tool_proxy.transport_not_allowed",
                f"工具 {name} 的 transport={definition.transport} 不在允许范围内",
            )
        schema = definition.input_schema
        if schema:
            errors = sorted(
                Draft202012Validator(schema).iter_errors(arguments),
                key=lambda item: list(item.path),
            )
            if errors:
                return BrokerDecision(
                    False, "tool_proxy.invalid_arguments",
                    f"工具 {name} 的参数不符合 schema：{errors[0].message}"[:1000],
                )
        # A write always pauses for a human. A read only pauses when the tenant
        # explicitly bound it with requires_approval.
        return BrokerDecision(
            True,
            approval_required=is_write or definition.requires_approval,
            definition=definition,
        )

    def _complete_approval(self, call: BrokerCall, status: str, *, result: Any = None,
                           error: str = "") -> None:
        """Record the proxied execution on the approval's own execution row."""
        if self._approval_gate is None or not call.approval_id:
            return
        try:
            self._approval_gate.complete(
                ApprovalOutcome(True, approval_id=call.approval_id),
                status=status, result=result, error=error,
            )
        except Exception:
            # Bookkeeping must never turn a completed call into a failed one;
            # the durable ledger remains the authoritative execution record.
            pass

    def _transient_failure(self, error: TransientToolError, respond) -> ToolResponse:
        reason = str(error.reason or "transient")
        if reason == "approval_required":
            code, status, retryable = "tool_proxy.approval_required", "denied", False
        elif reason == "policy_denied":
            code, status, retryable = "tool_proxy.policy_denied", "denied", False
        elif reason == "files_scope_denied":
            code, status, retryable = "tool_proxy.files_scope_denied", "denied", False
        elif reason == "not_found":
            code, status, retryable = "tool_proxy.tool_not_found", "denied", False
        elif reason == "budget_exceeded":
            code, status, retryable = "tool_proxy.budget_exceeded", "denied", False
        elif reason == "result_too_large":
            code, status, retryable = "tool_proxy.result_too_large", "failed", False
        elif reason == "uncertain":
            code, status, retryable = "tool_proxy.uncertain", "failed", False
        else:
            code, status, retryable = "tool_proxy.execution_failed", "failed", False
        message = str(error)[:1000] or "工具执行失败"
        return respond(status, error=ToolError(code, message, retryable=retryable))

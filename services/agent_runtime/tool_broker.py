"""HARNESS-05: controlled Tool Broker for external Harness requests.

The broker is an *adapter*, not a second permission system. It sits between the
``ipx-tool-proxy-v1`` channel and the existing ``execution.make_executor``
pipeline, so Tool Policy, agent bindings, approval gates and the Workspace
store keep deciding what may run.

HARNESS-05 deliberately opens a read-only closure only:

* ``workspace_read`` and ``workspace_list`` (LOW risk, builtin, no side
  effects) are the only dispatchable tools;
* the broker is disabled unless an administrator enables the global switch,
  verified isolation exists and the current Run actually started isolated;
* everything else is answered with a structured ``denied`` response.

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

from services.agent_runtime.orchestrator import TransientToolError
from services.agent_runtime.redaction import redact_json
from services.agent_runtime.tool_proxy import ToolError, ToolRequest, ToolResponse

MAX_REQUESTS_PER_RUN = 64
MAX_RESPONSE_BYTES = 256 * 1024
MAX_EXECUTION_MS = 120_000

#: The only tools the broker may dispatch in HARNESS-05. Names are not enough:
#: every one of them must also resolve to LOW risk and the ``builtin``
#: transport in the tenant tool registry.
READ_ONLY_TOOL_ALLOWLIST = frozenset({"workspace_read", "workspace_list"})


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


@dataclass(frozen=True)
class ToolDefinitionSnapshot:
    """The registry facts the broker needs; resolved by the API layer."""

    name: str
    risk_level: str = ""
    transport: str = ""
    input_schema: Mapping[str, Any] | None = None
    requires_approval: bool = False
    bound: bool = True


@dataclass(frozen=True)
class BrokerDecision:
    allowed: bool
    code: str = ""
    reason: str = ""


Executor = Callable[[str, dict[str, Any]], Awaitable[Any]]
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
    ) -> None:
        self.context = context
        self._dispatch = dispatch
        self._resolve_tool = resolve_tool
        self.enabled = enabled
        self.disabled_reason = disabled_reason
        self.max_requests = max_requests
        self.max_response_bytes = max_response_bytes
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

        decision = self._authorize(request)
        if not decision.allowed:
            return respond("denied", error=ToolError(decision.code, decision.reason[:1000]))

        try:
            result = await asyncio.wait_for(
                self._dispatch(request.tool_name, dict(request.arguments)),
                timeout=min(request.timeout_ms, MAX_EXECUTION_MS) / 1000,
            )
        except asyncio.TimeoutError:
            return respond("timed_out", error=ToolError(
                "tool_proxy.execution_timeout",
                f"工具执行超过 {min(request.timeout_ms, MAX_EXECUTION_MS)}ms",
            ))
        except TransientToolError as error:
            return self._transient_failure(error, respond)
        except asyncio.CancelledError:
            raise
        except Exception:
            # Never leak a stack trace or internal identifiers to the Harness.
            return respond("failed", error=ToolError(
                "tool_proxy.execution_failed", "工具执行失败",
            ))

        clean = redact_json(result)
        if _size(clean) > self.max_response_bytes:
            return respond("failed", error=ToolError(
                "tool_proxy.result_too_large",
                f"工具结果超过 {self.max_response_bytes} 字节上限",
            ))
        return respond("succeeded", result=clean)

    # ------------------------------------------------------------------
    # Authorization

    def _authorize(self, request: ToolRequest) -> BrokerDecision:
        name = request.tool_name
        if name not in READ_ONLY_TOOL_ALLOWLIST:
            return BrokerDecision(
                False, "tool_proxy.tool_not_allowed",
                f"工具 {name} 不在 HARNESS-05 只读白名单内",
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
                f"工具 {name} 的 transport={definition.transport} 不在只读范围内",
            )
        if definition.requires_approval:
            # HARNESS-06 owns approvals; never auto-approve a human decision.
            return BrokerDecision(
                False, "tool_proxy.approval_required",
                f"工具 {name} 需要人工审批，HARNESS-06 之前的代理不会自动批准",
            )
        schema = definition.input_schema
        if schema:
            errors = sorted(
                Draft202012Validator(schema).iter_errors(request.arguments),
                key=lambda item: list(item.path),
            )
            if errors:
                return BrokerDecision(
                    False, "tool_proxy.invalid_arguments",
                    f"工具 {name} 的参数不符合 schema：{errors[0].message}"[:1000],
                )
        return BrokerDecision(True)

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

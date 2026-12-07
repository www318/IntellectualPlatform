"""HARNESS-05: Tool Broker authorization, lifecycle and response handling."""
from __future__ import annotations

import asyncio

from services.agent_runtime.orchestrator import TransientToolError
from services.agent_runtime.harness_approval import ApprovalOutcome
from services.agent_runtime.tool_broker import (
    READ_ONLY_TOOL_ALLOWLIST,
    WRITE_TOOL_ALLOWLIST,
    BrokerRunContext,
    HarnessToolBroker,
    ToolDefinitionSnapshot,
)
from services.agent_runtime.tool_proxy import ToolRequest

_CONTEXT = BrokerRunContext(
    tenant_id="tenant-1", user_id="user-1", agent_id="agent-1", run_id="run-1",
    allowed_tools=frozenset({"workspace_read", "workspace_list"}),
)

_SCHEMA = {
    "type": "object",
    "properties": {"path": {"type": "string", "minLength": 1}},
    "required": ["path"],
    "additionalProperties": False,
}


def _request(request_id: str = "req-1", tool: str = "workspace_read",
             arguments: dict | None = None, timeout_ms: int = 5000,
             cancelled: bool = False) -> ToolRequest:
    return ToolRequest(
        request_id=request_id, tool_name=tool,
        arguments={"path": "README.md"} if arguments is None else arguments,
        timeout_ms=timeout_ms, cancelled=cancelled,
    )


def _definition(**overrides) -> ToolDefinitionSnapshot:
    values = {
        "name": "workspace_read", "risk_level": "LOW", "transport": "builtin",
        "input_schema": _SCHEMA, "requires_approval": False, "bound": True,
    }
    values.update(overrides)
    return ToolDefinitionSnapshot(**values)


def _broker(dispatch=None, *, definition=None, enabled: bool = True,
            context: BrokerRunContext = _CONTEXT, **kwargs) -> HarnessToolBroker:
    async def default_dispatch(call):
        return {"content": "ok", "path": call.arguments.get("path")}

    return HarnessToolBroker(
        context=context,
        dispatch=dispatch or default_dispatch,
        resolve_tool=lambda name: definition if definition is not None else _definition(),
        enabled=enabled,
        **kwargs,
    )


def _handle(broker: HarnessToolBroker, request: ToolRequest | None = None,
            isolated: bool = True):
    return asyncio.run(broker.handle_request(request or _request(), isolated=isolated))


def test_only_read_only_tools_are_allowlisted():
    assert READ_ONLY_TOOL_ALLOWLIST == {"workspace_read", "workspace_list", "knowledge_search"}
    assert WRITE_TOOL_ALLOWLIST == {"workspace_write"}


def test_disabled_broker_denies():
    response = _handle(_broker(enabled=False, disabled_reason="off"))
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.not_enabled"
    assert response.error.message == "off"


def test_unmanaged_run_is_denied():
    response = _handle(_broker(), isolated=False)
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.isolation_not_established"


def test_tool_outside_allowlist_is_denied():
    response = _handle(_broker(), _request(tool="local_run_command"))
    assert response.error.code == "tool_proxy.tool_not_allowed"


def test_tool_not_in_run_authorization_is_denied():
    context = BrokerRunContext(
        tenant_id="t", user_id="u", agent_id="a", run_id="r",
        allowed_tools=frozenset({"workspace_list"}),
    )
    response = _handle(_broker(context=context))
    assert response.error.code == "tool_proxy.tool_not_bound"


def test_unbound_tool_is_denied():
    response = _handle(_broker(definition=_definition(bound=False)))
    assert response.error.code == "tool_proxy.tool_not_bound"


def test_missing_tool_is_denied():
    broker = HarnessToolBroker(
        context=_CONTEXT, dispatch=lambda *_: None, resolve_tool=lambda name: None,
        enabled=True,
    )
    response = _handle(broker)
    assert response.error.code == "tool_proxy.tool_not_found"


def test_non_low_risk_tool_is_denied():
    response = _handle(_broker(definition=_definition(risk_level="MEDIUM")))
    assert response.error.code == "tool_proxy.tool_not_allowed"


def test_non_builtin_transport_is_denied():
    response = _handle(_broker(definition=_definition(transport="device")))
    assert response.error.code == "tool_proxy.transport_not_allowed"


def test_tool_requiring_approval_is_denied():
    response = _handle(_broker(definition=_definition(requires_approval=True)))
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.approval_required"


def test_invalid_arguments_are_denied_before_dispatch():
    called = False

    async def dispatch(call):
        nonlocal called
        called = True
        return {}

    response = _handle(_broker(dispatch=dispatch), _request(arguments={"path": ""}))
    assert response.error.code == "tool_proxy.invalid_arguments"
    assert called is False


def test_successful_read_is_redacted_and_measured():
    async def dispatch(call):
        return {"content": "ok", "api_key": "sk-live", "path": call.arguments["path"]}

    response = _handle(_broker(dispatch=dispatch))
    assert response.status == "succeeded"
    assert response.result["api_key"] == "[redacted]"
    assert response.result["content"] == "ok"
    assert response.duration_ms >= 0


def test_transient_policy_denial_maps_to_structured_denial():
    async def dispatch(call):
        raise TransientToolError("read-only run denied", "policy_denied")

    response = _handle(_broker(dispatch=dispatch))
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.policy_denied"
    assert response.error.retryable is False


def test_uncertain_is_not_reported_as_retryable_success():
    async def dispatch(call):
        raise TransientToolError("device ack lost", "uncertain")

    response = _handle(_broker(dispatch=dispatch))
    assert response.status == "failed"
    assert response.error.code == "tool_proxy.uncertain"
    assert response.error.retryable is False


def test_executor_failure_does_not_leak_details():
    async def dispatch(call):
        raise RuntimeError("secret stack trace /internal/path")

    response = _handle(_broker(dispatch=dispatch))
    assert response.status == "failed"
    assert response.error.code == "tool_proxy.execution_failed"
    assert "secret" not in response.error.message
    assert "internal" not in response.error.message


def test_execution_timeout():
    async def dispatch(call):
        await asyncio.sleep(0.2)
        return {}

    response = _handle(_broker(dispatch=dispatch), _request(timeout_ms=10))
    assert response.status == "timed_out"
    assert response.error.code == "tool_proxy.execution_timeout"


def test_oversized_response_is_rejected():
    async def dispatch(call):
        return {"content": "x" * 300_000}

    response = _handle(_broker(dispatch=dispatch))
    assert response.status == "failed"
    assert response.error.code == "tool_proxy.result_too_large"


def test_duplicate_request_id_is_denied():
    broker = _broker()
    first = asyncio.run(broker.handle_request(_request(), isolated=True))
    second = asyncio.run(broker.handle_request(_request(), isolated=True))
    assert first.status == "succeeded"
    assert second.status == "denied"
    assert second.error.code == "tool_proxy.duplicate_request"


def test_request_limit():
    broker = _broker(max_requests=2)
    asyncio.run(broker.handle_request(_request("r1"), isolated=True))
    asyncio.run(broker.handle_request(_request("r2"), isolated=True))
    response = asyncio.run(broker.handle_request(_request("r3"), isolated=True))
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.request_limit"


def test_closed_broker_rejects_new_requests():
    broker = _broker()
    broker.close()
    response = asyncio.run(broker.handle_request(_request(), isolated=True))
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.run_cancelled"


def test_cancelled_request_is_answered_cancelled():
    response = _handle(_broker(), _request(cancelled=True))
    assert response.status == "cancelled"
    assert response.cancelled is True


# ---------------------------------------------------------------------------
# HARNESS-06: writes and approvals

_WRITE_CONTEXT = BrokerRunContext(
    tenant_id="tenant-1", user_id="user-1", agent_id="agent-1", run_id="run-1",
    allowed_tools=frozenset({"workspace_read", "workspace_list", "workspace_write"}),
    files_scope={
        "allowed_paths": ["notes/**"], "denied_paths": [],
        "read_permissions": True, "write_permissions": True, "delete_permissions": False,
    },
)

_WRITE_SCHEMA = {
    "type": "object",
    "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
    "required": ["path", "content"],
    "additionalProperties": False,
}


def _write_definition(**overrides) -> ToolDefinitionSnapshot:
    values = {
        "name": "workspace_write", "risk_level": "LOW", "transport": "builtin",
        "input_schema": _WRITE_SCHEMA, "requires_approval": False, "bound": True,
        "tool_id": "tool-write",
    }
    values.update(overrides)
    return ToolDefinitionSnapshot(**values)


class _FakeGate:
    def __init__(self, outcome: ApprovalOutcome):
        self.outcome = outcome
        self.requested: dict | None = None
        self.completed: tuple | None = None

    async def request(self, **kwargs):
        self.requested = kwargs
        return self.outcome

    def complete(self, outcome, *, status, result=None, error=""):
        self.completed = (status, result, error)


def _write_broker(gate, *, context=_WRITE_CONTEXT, dispatch=None, **kwargs):
    async def default_dispatch(call):
        return {"path": call.arguments["path"], "bytes": 5}

    return HarnessToolBroker(
        context=context, dispatch=dispatch or default_dispatch,
        resolve_tool=lambda name: _write_definition(),
        enabled=True, approval_gate=gate, **kwargs,
    )


def _write_request(request_id: str = "req-write") -> ToolRequest:
    return _request(request_id, tool="workspace_write",
                    arguments={"path": "notes/todo.md", "content": "hello"})


def test_write_without_gate_is_denied():
    response = _handle(_write_broker(None), _write_request())
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.approval_required"


def test_write_pauses_for_approval_and_records_completion():
    gate = _FakeGate(ApprovalOutcome(True, approval_id="approval-1"))
    response = _handle(_write_broker(gate), _write_request())
    assert response.status == "succeeded"
    assert gate.requested["arguments"] == {"path": "notes/todo.md", "content": "hello"}
    assert gate.requested["tool_id"] == "tool-write"
    assert gate.requested["step_id"].startswith("harness:")
    assert gate.completed[0] == "completed"


def test_rejected_write_is_not_dispatched():
    called = False

    async def dispatch(call):
        nonlocal called
        called = True
        return {}

    gate = _FakeGate(ApprovalOutcome(
        False, code="tool_proxy.approval_rejected", reason="no",
    ))
    response = _handle(_write_broker(gate, dispatch=dispatch), _write_request())
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.approval_rejected"
    assert called is False


def test_cancelled_approval_is_reported_cancelled():
    gate = _FakeGate(ApprovalOutcome(
        False, code="tool_proxy.run_cancelled", reason="cancelled",
    ))
    response = _handle(_write_broker(gate), _write_request())
    assert response.status == "cancelled"
    assert response.cancelled is True


def test_write_is_refused_in_read_only_mode():
    async def dispatch(call):
        raise AssertionError("must not dispatch")

    context = BrokerRunContext(
        tenant_id="t", user_id="u", agent_id="a", run_id="r",
        allowed_tools=frozenset({"workspace_write"}), permission_mode="read_only",
    )
    response = _handle(_write_broker(None, context=context, dispatch=dispatch), _write_request())
    assert response.error.code == "tool_proxy.policy_denied"


def test_write_is_refused_when_a_worktree_is_bound():
    context = BrokerRunContext(
        tenant_id="t", user_id="u", agent_id="a", run_id="r",
        allowed_tools=frozenset({"workspace_write"}), requires_worktree=True,
    )
    response = _handle(_write_broker(None, context=context), _write_request())
    assert response.error.code == "tool_proxy.files_scope_denied"


def test_write_outside_files_scope_never_reaches_approval():
    gate = _FakeGate(ApprovalOutcome(True, approval_id="approval-1"))
    response = _handle(
        _write_broker(gate), _write_request(),
    )
    assert response.status == "succeeded"
    assert gate.requested is not None

    outside = _request("req-outside", tool="workspace_write",
                       arguments={"path": "secrets/token.txt", "content": "x"})
    response = _handle(_write_broker(gate), outside)
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.files_scope_denied"


def test_identical_request_id_never_opens_a_second_approval():
    gate = _FakeGate(ApprovalOutcome(True, approval_id="approval-1"))
    broker = _write_broker(gate)
    first = asyncio.run(broker.handle_request(_write_request("same"), isolated=True))
    second = asyncio.run(broker.handle_request(_write_request("same"), isolated=True))
    assert first.status == "succeeded"
    assert second.error.code == "tool_proxy.duplicate_request"
    assert gate.requested is not None


# ---------------------------------------------------------------------------
# knowledge_search is bound to the Run's knowledge base server-side

_KB_SCHEMA = {
    "type": "object",
    "properties": {
        "knowledge_base_id": {"type": "string"},
        "query": {"type": "string", "minLength": 2},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
    },
    "required": ["knowledge_base_id", "query"],
    "additionalProperties": False,
}


def _kb_broker(dispatch=None, *, kb_id: str = "kb-1"):
    async def default_dispatch(call):
        return {"answer": "ok", "citations": [], "kb": call.arguments["knowledge_base_id"]}

    return HarnessToolBroker(
        context=BrokerRunContext(
            tenant_id="tenant-1", user_id="user-1", agent_id="agent-1", run_id="run-1",
            allowed_tools=frozenset({"knowledge_search"}), knowledge_base_id=kb_id,
        ),
        dispatch=dispatch or default_dispatch,
        resolve_tool=lambda name: ToolDefinitionSnapshot(
            name="knowledge_search", risk_level="LOW", transport="builtin",
            input_schema=_KB_SCHEMA, bound=True, tool_id="tool-kb",
        ),
        enabled=True,
    )


def test_knowledge_search_uses_the_run_bound_knowledge_base():
    seen: dict = {}

    async def dispatch(call):
        seen.update(call.arguments)
        return {"answer": "ok", "citations": []}

    response = _handle(
        _kb_broker(dispatch), _request("req-kb", tool="knowledge_search", arguments={"query": "policy"}),
    )
    assert response.status == "succeeded"
    assert seen["knowledge_base_id"] == "kb-1"


def test_knowledge_search_cannot_switch_knowledge_base():
    response = _handle(
        _kb_broker(), _request("req-kb-2", tool="knowledge_search",
                               arguments={"knowledge_base_id": "kb-2", "query": "policy"}),
    )
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.policy_denied"


def test_knowledge_search_without_a_bound_knowledge_base_is_denied():
    response = _handle(
        _kb_broker(kb_id=""), _request("req-kb-3", tool="knowledge_search",
                                       arguments={"query": "policy"}),
    )
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.tool_not_found"

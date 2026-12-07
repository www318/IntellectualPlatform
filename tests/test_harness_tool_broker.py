"""HARNESS-05: Tool Broker authorization, lifecycle and response handling."""
from __future__ import annotations

import asyncio

from services.agent_runtime.orchestrator import TransientToolError
from services.agent_runtime.tool_broker import (
    READ_ONLY_TOOL_ALLOWLIST,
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
    async def default_dispatch(tool: str, arguments: dict):
        return {"content": "ok", "path": arguments.get("path")}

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
    assert READ_ONLY_TOOL_ALLOWLIST == {"workspace_read", "workspace_list"}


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
    response = _handle(_broker(), _request(tool="workspace_write"))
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

    async def dispatch(tool: str, arguments: dict):
        nonlocal called
        called = True
        return {}

    response = _handle(_broker(dispatch=dispatch), _request(arguments={"path": ""}))
    assert response.error.code == "tool_proxy.invalid_arguments"
    assert called is False


def test_successful_read_is_redacted_and_measured():
    async def dispatch(tool: str, arguments: dict):
        return {"content": "ok", "api_key": "sk-live", "path": arguments["path"]}

    response = _handle(_broker(dispatch=dispatch))
    assert response.status == "succeeded"
    assert response.result["api_key"] == "[redacted]"
    assert response.result["content"] == "ok"
    assert response.duration_ms >= 0


def test_transient_policy_denial_maps_to_structured_denial():
    async def dispatch(tool: str, arguments: dict):
        raise TransientToolError("read-only run denied", "policy_denied")

    response = _handle(_broker(dispatch=dispatch))
    assert response.status == "denied"
    assert response.error.code == "tool_proxy.policy_denied"
    assert response.error.retryable is False


def test_uncertain_is_not_reported_as_retryable_success():
    async def dispatch(tool: str, arguments: dict):
        raise TransientToolError("device ack lost", "uncertain")

    response = _handle(_broker(dispatch=dispatch))
    assert response.status == "failed"
    assert response.error.code == "tool_proxy.uncertain"
    assert response.error.retryable is False


def test_executor_failure_does_not_leak_details():
    async def dispatch(tool: str, arguments: dict):
        raise RuntimeError("secret stack trace /internal/path")

    response = _handle(_broker(dispatch=dispatch))
    assert response.status == "failed"
    assert response.error.code == "tool_proxy.execution_failed"
    assert "secret" not in response.error.message
    assert "internal" not in response.error.message


def test_execution_timeout():
    async def dispatch(tool: str, arguments: dict):
        await asyncio.sleep(0.2)
        return {}

    response = _handle(_broker(dispatch=dispatch), _request(timeout_ms=10))
    assert response.status == "timed_out"
    assert response.error.code == "tool_proxy.execution_timeout"


def test_oversized_response_is_rejected():
    async def dispatch(tool: str, arguments: dict):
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

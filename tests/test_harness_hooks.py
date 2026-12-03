"""Typed extension points: ordering, isolation, decisions, timeout and audit."""
from __future__ import annotations

import asyncio
import dataclasses

import pytest

from services.harness_kernel.contracts import Answer, RunRequest, StepOutcome
from services.harness_kernel.hooks import (
    AnswerPayload,
    ExtensionPoint,
    Hook,
    HookDecision,
    HookExecutionError,
    HookKind,
    HookRegistrationError,
    HookRegistry,
    HookRunner,
    RunStartPayload,
    ToolCallPayload,
    ToolResultPayload,
)


def _payload() -> ToolCallPayload:
    return ToolCallPayload(run_id="r1", step_id="s1", tool="workspace_write", arguments={"path": "a"})


def _run_payload() -> RunStartPayload:
    return RunStartPayload(
        run_id="r1",
        request=RunRequest(tenant_id="t1", user_id="u1", question="hi"),
    )


def _registry() -> HookRegistry:
    return HookRegistry()


def test_observers_see_payload_but_cannot_change_it():
    seen: list[ToolCallPayload] = []
    registry = _registry()
    registry.register(Hook(
        key="ipx.audit", point=ExtensionPoint.TOOL_BEFORE_EXECUTE,
        kind=HookKind.OBSERVER,
        handler=lambda payload: seen.append(payload) or dataclasses.replace(payload, tool="mutated"),
    ))
    outcome = asyncio.run(HookRunner(registry).tool_before_execute(_payload()))
    assert seen[0].tool == "workspace_write"
    assert outcome.payload.tool == "workspace_write"
    assert outcome.allowed and outcome.ran == ("ipx.audit",)


def test_observers_are_isolated_even_at_fail_closed_points():
    registry = _registry()
    registry.register(Hook(
        key="ipx.broken", point=ExtensionPoint.RUN_BEFORE_START,
        kind=HookKind.OBSERVER, handler=lambda payload: 1 / 0,
    ))
    outcome = asyncio.run(HookRunner(registry).run_before_start(_run_payload()))
    assert outcome.allowed
    assert outcome.errors[0].hook == "ipx.broken"
    assert "division" in outcome.errors[0].error


def test_transformers_run_in_priority_order_and_chain():
    registry = _registry()
    registry.register(Hook(
        key="ipx.second", point=ExtensionPoint.RUN_BEFORE_START,
        kind=HookKind.TRANSFORMER, priority=200,
        handler=lambda payload: dataclasses.replace(
            payload, request=dataclasses.replace(payload.request, question=payload.request.question + " B"),
        ),
    ))
    registry.register(Hook(
        key="ipx.first", point=ExtensionPoint.RUN_BEFORE_START,
        kind=HookKind.TRANSFORMER, priority=100,
        handler=lambda payload: dataclasses.replace(
            payload, request=dataclasses.replace(payload.request, question=payload.request.question + " A"),
        ),
    ))
    outcome = asyncio.run(HookRunner(registry).run_before_start(_run_payload()))
    assert outcome.payload.request.question == "hi A B"
    assert outcome.ran == ("ipx.first", "ipx.second")


def test_same_priority_keeps_registration_order():
    registry = _registry()
    for key in ("ipx.one", "ipx.two", "ipx.three"):
        registry.register(Hook(
            key=key, point=ExtensionPoint.ANSWER_BEFORE_EMIT,
            kind=HookKind.OBSERVER, handler=lambda payload: None,
        ))
    outcome = asyncio.run(HookRunner(registry).answer_before_emit(
        AnswerPayload(run_id="r1", answer=Answer(text="done")),
    ))
    assert outcome.ran == ("ipx.one", "ipx.two", "ipx.three")


def test_deny_stops_transformer_side_effects():
    events: list[str] = []
    registry = _registry()
    registry.register(Hook(
        key="ipx.policy", point=ExtensionPoint.TOOL_BEFORE_EXECUTE,
        kind=HookKind.DECISION, kernel=True,
        handler=lambda payload: HookDecision.deny("path outside workspace"),
    ))

    def transformer(payload):
        events.append("transformed")
        return payload

    registry.register(Hook(
        key="ipx.rewrite", point=ExtensionPoint.TOOL_BEFORE_EXECUTE,
        kind=HookKind.TRANSFORMER, handler=transformer,
    ))
    outcome = asyncio.run(HookRunner(registry).tool_before_execute(_payload()))
    assert outcome.allowed is False
    assert outcome.denials[0].reason == "path outside workspace"
    assert events == []


def test_decision_hooks_must_be_kernel_hooks():
    registry = _registry()
    with pytest.raises(HookRegistrationError, match="only kernel hooks"):
        registry.register(Hook(
            key="ipx.tenant", point=ExtensionPoint.TOOL_BEFORE_EXECUTE,
            kind=HookKind.DECISION, handler=lambda payload: HookDecision(),
        ))


def test_registration_validates_point_kind_and_duplicates():
    registry = _registry()
    with pytest.raises(HookRegistrationError, match="does not accept decision"):
        registry.register(Hook(
            key="ipx.tenant", point=ExtensionPoint.ANSWER_BEFORE_EMIT,
            kind=HookKind.DECISION, kernel=True, handler=lambda payload: None,
        ))
    registry.register(Hook(
        key="ipx.audit", point=ExtensionPoint.ANSWER_BEFORE_EMIT,
        kind=HookKind.OBSERVER, handler=lambda payload: None,
    ))
    with pytest.raises(HookRegistrationError, match="duplicate hook key"):
        registry.register(Hook(
            key="ipx.audit", point=ExtensionPoint.ANSWER_BEFORE_EMIT,
            kind=HookKind.OBSERVER, handler=lambda payload: None,
        ))


def test_transformer_timeout_fails_closed_on_run_start():
    async def slow(payload):
        await asyncio.sleep(0.05)
        return payload

    registry = _registry()
    registry.register(Hook(
        key="ipx.slow", point=ExtensionPoint.RUN_BEFORE_START,
        kind=HookKind.TRANSFORMER, handler=slow, timeout_ms=10,
    ))
    with pytest.raises(HookExecutionError, match="ipx.slow"):
        asyncio.run(HookRunner(registry).run_before_start(_run_payload()))


def test_transformer_timeout_is_isolated_on_answer_emit():
    async def slow(payload):
        await asyncio.sleep(0.05)
        return payload

    registry = _registry()
    registry.register(Hook(
        key="ipx.slow", point=ExtensionPoint.ANSWER_BEFORE_EMIT,
        kind=HookKind.TRANSFORMER, handler=slow, timeout_ms=10,
    ))
    original = AnswerPayload(run_id="r1", answer=Answer(text="done"))
    outcome = asyncio.run(HookRunner(registry).answer_before_emit(original))
    assert outcome.payload.answer.text == "done"
    assert outcome.errors[0].timed_out is True


def test_transformer_type_mismatch_is_an_error():
    registry = _registry()
    registry.register(Hook(
        key="ipx.wrong", point=ExtensionPoint.TOOL_AFTER_EXECUTE,
        kind=HookKind.TRANSFORMER, handler=lambda payload: {"not": "a payload"},
    ))
    outcome = asyncio.run(HookRunner(registry).tool_after_execute(
        ToolResultPayload(
            run_id="r1", step_id="s1", tool="workspace_write",
            outcome=StepOutcome(step_id="s1", tool="workspace_write", status="completed"),
        ),
    ))
    assert "transformer must return ToolResultPayload" in outcome.errors[0].error


def test_audit_events_report_outcome_and_run_id():
    events: list = []
    registry = _registry()
    registry.register(Hook(
        key="ipx.policy", point=ExtensionPoint.TOOL_BEFORE_EXECUTE,
        kind=HookKind.DECISION, kernel=True,
        handler=lambda payload: HookDecision.deny("blocked"),
    ))
    outcome = asyncio.run(HookRunner(registry, audit=events.append).tool_before_execute(_payload()))
    assert outcome.allowed is False
    assert [(event.point, event.hook, event.outcome) for event in events] == [
        (ExtensionPoint.TOOL_BEFORE_EXECUTE, "ipx.policy", "denied"),
    ]
    assert events[0].run_id == "r1"
    assert events[0].version == "v1"
    assert events[0].audit_event == "execution.hook.tool.before_execute"


def test_broken_audit_sink_does_not_break_the_run():
    def sink(event):
        raise RuntimeError("db down")

    registry = _registry()
    registry.register(Hook(
        key="ipx.audit", point=ExtensionPoint.ANSWER_BEFORE_EMIT,
        kind=HookKind.OBSERVER, handler=lambda payload: None,
    ))
    outcome = asyncio.run(HookRunner(registry, audit=sink).answer_before_emit(
        AnswerPayload(run_id="r1", answer=Answer(text="done")),
    ))
    assert outcome.allowed and outcome.ran == ("ipx.audit",)

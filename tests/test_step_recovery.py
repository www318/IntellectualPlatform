"""恢复事件与「结果未知」语义。

对应 docs/desktop-agent-cc-haha-adoption-guide.md 第三节：
重试、暂停、恢复与取消都要能从持久事件流重建，且结果未知不能被记成普通失败。
"""
from __future__ import annotations

import asyncio

from services.agent_runtime.orchestrator import (
    STATUS_UNCERTAIN,
    Plan,
    PlanStep,
    TransientToolError,
    execute_plan,
)
from services.api.execution_events import PERSISTED, map_event


def _run(plan: Plan, executor, events: list[dict]):
    async def sink(event):
        events.append(event)

    async def go():
        return await execute_plan(plan, executor, on_event=sink)

    return asyncio.run(go())


def test_a_read_only_retry_is_recorded_before_the_next_attempt():
    events: list[dict] = []
    calls: list[int] = []

    async def executor(step, arguments):
        calls.append(1)
        if len(calls) == 1:
            raise TransientToolError("upstream hiccup", "transient")
        return {"ok": True}

    outcomes = _run(
        Plan(steps=[PlanStep("s1", "web_fetch", {"url": "https://example.test"})]),
        executor,
        events,
    )

    assert outcomes[0].status == "completed"
    assert outcomes[0].attempts == 2
    recovery = [event for event in events if event["type"] == "step_recovery"]
    assert len(recovery) == 1
    assert recovery[0]["reason"] == "retry"
    assert recovery[0]["attempt"] == 1
    assert recovery[0]["next_attempt"] == 2
    assert recovery[0]["max_attempts"] == 3
    assert recovery[0]["requires_observation"] is False
    assert recovery[0]["delay_ms"] > 0


def test_a_write_timeout_is_uncertain_and_not_redelivered():
    events: list[dict] = []
    calls: list[str] = []

    async def executor(step, arguments):
        calls.append(step.tool)
        raise asyncio.TimeoutError()

    outcomes = _run(
        Plan(steps=[PlanStep("s1", "local_write_file", {"path": "notes.txt", "content": "x"})]),
        executor,
        events,
    )

    # 写操作超时：动作可能已经落盘，不能再发一次，也不能记成普通失败。
    assert len(calls) == 1
    assert outcomes[0].status == STATUS_UNCERTAIN
    assert outcomes[0].attempts == 1
    recovery = [event for event in events if event["type"] == "step_recovery"]
    assert len(recovery) == 1
    assert recovery[0]["reason"] == "observe_before_retry"
    assert recovery[0]["requires_observation"] is True
    assert recovery[0]["next_attempt"] is None


def test_a_definite_rejection_stays_a_failure():
    async def executor(step, arguments):
        raise TransientToolError("patch did not apply", "tool_rejected")

    outcomes = _run(
        Plan(steps=[PlanStep("s1", "local_apply_patch", {"path": "a.py", "patch": ""})]),
        executor,
        [],
    )

    assert outcomes[0].status == "failed"


def test_recovery_events_are_persisted_with_their_decision_fields():
    assert "step_recovery" in PERSISTED

    mapped = map_event(
        {
            "type": "step_recovery", "step_id": "s1", "tool": "computer_click",
            "reason": "observe_before_retry", "attempt": 1, "next_attempt": None,
            "max_attempts": 1, "delay_ms": 0, "requires_observation": True,
            "detail": "操作可能已生效",
        },
        "run-1", 7, "agent",
    )

    assert mapped is not None
    event_type, status, index_status, payload = mapped
    assert event_type == "execution.step.recovery"
    assert status == "running"
    # 恢复不是终态：索引里的运行状态不能被它改写。
    assert index_status is None
    assert payload["requires_observation"] is True
    assert payload["attempt"] == 1
    assert payload["next_attempt"] is None
    assert payload["detail"] == "操作可能已生效"


def test_an_uncertain_step_is_reported_as_uncertain_not_failed():
    mapped = map_event(
        {
            "type": "step_finished", "step_id": "s2", "tool": "computer_click",
            "status": "uncertain", "duration_ms": 12, "attempts": 1,
            "error": "操作结果未知，请重新观察目标状态后再决定是否继续",
        },
        "run-1", 8, "agent",
    )

    assert mapped is not None
    event_type, status, index_status, payload = mapped
    assert event_type == "execution.step.uncertain"
    assert status == "uncertain"
    assert index_status == "uncertain"
    assert payload["attempts"] == 1
    assert payload["latency_ms"] == 12


def test_dispatch_failure_is_indexed_as_failed():
    from services.api.execution_events import execution_status

    assert execution_status("dispatch_failed") == "failed"
    assert execution_status("uncertain") == "uncertain"


def test_the_parallel_ceiling_is_configurable_but_clamped(monkeypatch):
    from services.agent_runtime.orchestrator import (
        DEFAULT_MAX_PARALLEL,
        default_max_parallel,
    )

    monkeypatch.setenv("IPX_RUN_MAX_PARALLEL", "3")
    assert default_max_parallel() == 3
    # 上限与下限都要钳制：0 会死锁调度器，过大的值等于没有上限。
    monkeypatch.setenv("IPX_RUN_MAX_PARALLEL", "0")
    assert default_max_parallel() == 1
    monkeypatch.setenv("IPX_RUN_MAX_PARALLEL", "999")
    assert default_max_parallel() == 32
    monkeypatch.setenv("IPX_RUN_MAX_PARALLEL", "nonsense")
    assert default_max_parallel() == DEFAULT_MAX_PARALLEL

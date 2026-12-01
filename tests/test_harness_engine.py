"""P1: the kernel engine owns plan lookup, normalisation and execution order."""
from __future__ import annotations

import asyncio

import pytest

from services.harness_kernel import HarnessEngine, KernelError, RunBindings, RunRequest


def _request(question: str = "hello") -> RunRequest:
    return RunRequest(tenant_id="tenant-1", user_id="user-1", question=question)


def test_plan_reuses_an_existing_plan_and_normalizes_it():
    engine = HarnessEngine()
    raw = {"steps": ["a"], "question": "hello"}
    seen = []

    def normalize(plan):
        seen.append(plan)
        return {**plan, "steps": plan["steps"] + ["normalized"]}

    result = engine.plan(
        _request(),
        RunBindings(
            existing_plan=raw,
            plan_factory=lambda *_: pytest.fail("plan_factory must not be called"),
            normalize_plan=normalize,
        ),
    )

    assert result.reused is True
    assert result.plan == {"steps": ["a", "normalized"], "question": "hello"}
    assert seen == [raw]


def test_plan_builds_through_the_factory_with_context_aware_planner():
    engine = HarnessEngine()
    captured = {}

    def planner(question, schemas):
        captured["question"] = question
        captured["schemas"] = schemas
        return [{"tool": "search"}]

    def plan_factory(question, tools, planner_arg):
        captured["factory"] = (question, list(tools))
        return {"steps": list(planner_arg(question, [{"name": "search"}])), "question": question}

    result = engine.plan(
        _request("deploy?"),
        RunBindings(
            tools=[{"name": "search"}],
            planner=planner,
            plan_factory=plan_factory,
            context="company handbook",
            normalize_plan=lambda plan: {**plan, "normalized": True},
        ),
    )

    assert result.reused is False
    assert result.plan == {
        "steps": [{"tool": "search"}], "question": "deploy?", "normalized": True,
    }
    assert captured["factory"] == ("deploy?", [{"name": "search"}])
    assert captured["question"] == "deploy?\n\ncompany handbook"
    assert captured["schemas"] == [{"name": "search"}]


def test_plan_without_a_factory_or_existing_plan_fails_closed():
    with pytest.raises(KernelError):
        HarnessEngine().plan(_request(), RunBindings())


def test_execute_forwards_the_executor_sink_and_cancel_check():
    engine = HarnessEngine()
    plan = {"steps": ["a"]}
    executor = object()
    calls = {}

    async def emit(event):
        calls.setdefault("events", []).append(event)

    async def run_plan(received_plan, received_executor, *, on_event, should_cancel):
        calls["plan"] = received_plan
        calls["executor"] = received_executor
        await on_event({"type": "step"})
        calls["cancelled"] = should_cancel()
        return ["outcome"]

    def should_cancel():
        return True

    bindings = RunBindings(
        executor=executor, run_plan=run_plan, emit=emit, should_cancel=should_cancel,
    )

    assert asyncio.run(engine.execute(plan, bindings)) == ["outcome"]
    assert calls["plan"] is plan
    assert calls["executor"] is executor
    assert calls["events"] == [{"type": "step"}]
    assert calls["cancelled"] is True


def test_execute_requires_an_executor_and_a_runner():
    engine = HarnessEngine()
    with pytest.raises(KernelError):
        asyncio.run(engine.execute({"steps": []}, RunBindings()))

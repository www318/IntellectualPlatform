"""Kernel execution adapter (P1).

The engine owns the generic order of one run: reuse an existing plan or build
one through the injected planner/plan factory, apply the caller's normaliser,
then execute the steps through the injected runner. It deliberately knows
nothing about knowledge bases, tools or agents; everything concrete arrives as
a binding, so the facade can keep the existing behaviour unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Sequence

from .contracts import RunRequest

Plan = Any
Planner = Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]]
PlanFactory = Callable[[str, Sequence[Mapping[str, Any]], Planner | None], Plan]
PlanNormalizer = Callable[[Plan], Plan]
PlanRunner = Callable[..., Awaitable[list[Any]]]
EventSink = Callable[[dict[str, Any]], Awaitable[None]]


class KernelError(RuntimeError):
    """The run cannot proceed because a required binding is missing."""


@dataclass(slots=True)
class RunBindings:
    """Everything the kernel may call during one run.

    The facade injects the current planner, plan factory, executor and event
    sink. ``existing_plan`` takes precedence over planning (a resumed run), and
    ``normalize_plan`` is applied to either source before execution.
    """

    tools: Sequence[Mapping[str, Any]] = ()
    planner: Planner | None = None
    plan_factory: PlanFactory | None = None
    existing_plan: Plan | None = None
    normalize_plan: PlanNormalizer | None = None
    context: str = ""
    executor: Any = None
    run_plan: PlanRunner | None = None
    emit: EventSink | None = None
    should_cancel: Callable[[], bool] | None = None


@dataclass(frozen=True, slots=True)
class PlanResult:
    """The plan the run will execute and where it came from."""

    plan: Plan
    reused: bool


class HarnessEngine:
    """Plan and execute one run through injected ports."""

    def plan(self, request: RunRequest, bindings: RunBindings) -> PlanResult:
        if bindings.existing_plan is not None:
            plan = bindings.existing_plan
            reused = True
        else:
            if bindings.plan_factory is None:
                raise KernelError("plan_factory is required to build a plan")
            planner = bindings.planner
            if bindings.context and planner is not None:
                planner = _with_context(planner, bindings.context)
            plan = bindings.plan_factory(request.question, bindings.tools, planner)
            reused = False
        if bindings.normalize_plan is not None:
            plan = bindings.normalize_plan(plan)
        return PlanResult(plan=plan, reused=reused)

    async def execute(self, plan: Plan, bindings: RunBindings) -> list[Any]:
        if bindings.executor is None:
            raise KernelError("executor is required to execute a plan")
        if bindings.run_plan is None:
            raise KernelError("run_plan is required to execute a plan")
        return await bindings.run_plan(
            plan,
            bindings.executor,
            on_event=bindings.emit,
            should_cancel=bindings.should_cancel,
        )


def _with_context(planner: Planner, context: str) -> Planner:
    """Give the planner the rendered context without changing its signature."""

    def planner_with_context(question: str, schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return planner(f"{question}\n\n{context}", schemas)

    return planner_with_context

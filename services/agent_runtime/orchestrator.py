"""Plan based orchestration for multi tool Agent runs (WP11.8).

A run is no longer "call one tool". It is a *plan*: an ordered set of steps,
each naming a tool, its arguments and the steps it depends on. The
orchestrator then

* groups the steps into **topological levels** and runs each level in
  parallel, so independent tools do not wait for each other
* **passes data between steps**: an argument may be written as
  ``{{step_id.field}}``, and any required argument that cannot be derived
  from the question is filled from the output of the step it depends on
* **retries** a transient failure with a backoff, but never retries a call
  that was refused by the approval gate or by an open circuit
* stops a branch whose dependency failed, and marks it as skipped

The executor is injected, so the orchestration is testable without a network
and without a model.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

#: ``{{step_id.field}}`` or ``{{step_id.nested.field}}``. A planner that emits
#: the single braced form is accepted too: the reference is unambiguous, and
#: rejecting it would send the literal text to the remote tool.
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}|\{\s*([A-Za-z0-9_.-]+)\s*\}")

STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"
STATUS_WAITING_APPROVAL = "waiting_approval"
STATUS_WAITING_INPUT = "waiting_input"

#: Failures that must not be retried: a decision was made, not a hiccup.
NON_RETRYABLE = {
    "approval_required", "circuit_open", "unauthorized", "forbidden", "uncertain",
    # 提问是等待用户输入，不是瞬时故障；重试只会生成重复的问题。
    "question_required",
    # Sandbox limits are deterministic: retrying would only burn more budget.
    "budget_exceeded", "result_too_large",
    # 设备离线或超时不会因为立刻重试就好转，重试只会把同一次本地调用发三遍。
    "device_unavailable",
    # 插件声明式拒绝是确定性决策，重试不会改变结论。
    "plugin_denied",
}


class OrchestrationError(RuntimeError):
    """The plan itself is broken, for example a dependency cycle."""


@dataclass
class PlanStep:
    """One tool invocation inside a plan."""

    step_id: str
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    description: str = ""
    timeout_seconds: float = 30.0
    max_attempts: int = 3
    #: Set by the executor when the tool needs an approval it does not have.
    approval_id: str = ""

    def required_arguments(self) -> list[str]:
        """The required properties of the tool schema, if the plan carries it."""
        schema = self.arguments.get("__schema__")
        if isinstance(schema, dict):
            return list(schema.get("required") or [])
        return []


@dataclass
class Plan:
    """An ordered set of steps."""

    steps: list[PlanStep] = field(default_factory=list)
    question: str = ""

    def by_id(self) -> dict[str, PlanStep]:
        return {step.step_id: step for step in self.steps}

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "steps": [
                {
                    "step_id": step.step_id,
                    "tool": step.tool,
                    "arguments": {k: v for k, v in step.arguments.items() if not k.startswith("__")},
                    "depends_on": list(step.depends_on),
                    "description": step.description,
                }
                for step in self.steps
            ],
        }


@dataclass
class StepOutcome:
    """The result of one executed step."""

    step_id: str
    tool: str
    status: str
    result: Any = None
    error: str = ""
    duration_ms: int = 0
    attempts: int = 0
    #: Set when the step stopped on the approval gate, so callers can hand the
    #: approval back to the user instead of only reporting a pause.
    approval_id: str | None = None
    #: Set when the step stopped waiting for the user's answer to a question.
    question_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "tool": self.tool,
            "status": self.status,
            "result": self.result,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "attempts": self.attempts,
            "approval_id": self.approval_id,
            "question_id": self.question_id,
        }


class TransientToolError(RuntimeError):
    """A failure that is worth retrying."""

    def __init__(
        self,
        message: str,
        reason: str = "transient",
        approval_id: str | None = None,
        question_id: str | None = None,
    ):
        super().__init__(message)
        self.reason = reason
        self.approval_id = approval_id
        self.question_id = question_id


#: The executor receives the resolved arguments and returns the tool result.
StepExecutor = Callable[[PlanStep, dict[str, Any]], Awaitable[Any]]


def topological_levels(plan: Plan) -> list[list[PlanStep]]:
    """Group the steps into levels that can run in parallel.

    A step belongs to the level after the deepest step it depends on, so every
    dependency is finished before its dependent starts.
    """
    steps = plan.by_id()
    levels: list[list[PlanStep]] = []
    resolved: set[str] = set()
    remaining = list(plan.steps)
    guard = 0
    while remaining:
        guard += 1
        if guard > len(plan.steps) + 1:
            raise OrchestrationError("the plan contains a dependency cycle")
        ready = [step for step in remaining if all(dep in resolved for dep in step.depends_on)]
        if not ready:
            raise OrchestrationError("the plan contains a dependency cycle")
        levels.append(ready)
        resolved.update(step.step_id for step in ready)
        ready_ids = {step.step_id for step in ready}
        remaining = [step for step in remaining if step.step_id not in ready_ids]
    return levels


def _lookup_field(payload: Any, path: str) -> Any:
    """Read ``a.b.c`` out of a nested mapping.

    A tool result arrives wrapped in the MCP envelope
    (``{"content": [...], "structuredContent": {...}}``), so a field the remote
    tool actually returned lives one level down. Both shapes are accepted here,
    otherwise the dependency hand over would silently find nothing.
    """
    current = payload
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        if part in current:
            current = current[part]
            continue
        structured = current.get("structuredContent")
        if isinstance(structured, dict) and part in structured:
            current = structured[part]
            continue
        return None
    return current


def is_placeholder(value: Any) -> bool:
    """Whether a value is a ``{{step.field}}`` reference, not data."""
    return isinstance(value, str) and PLACEHOLDER.fullmatch(value.strip()) is not None


def substitute_placeholders(value: Any, results: dict[str, Any]) -> Any:
    """Replace ``{{step.field}}`` placeholders with the values of earlier steps."""
    if isinstance(value, str):
        match = PLACEHOLDER.fullmatch(value.strip())
        if match:
            reference = match.group(1) or match.group(2)
            step_id, _, field_path = reference.partition(".")
            payload = results.get(step_id)
            if payload is None:
                return value
            resolved = _lookup_field(payload, field_path) if field_path else payload
            return resolved if resolved is not None else value
        return value
    if isinstance(value, dict):
        return {key: substitute_placeholders(item, results) for key, item in value.items()}
    if isinstance(value, list):
        return [substitute_placeholders(item, results) for item in value]
    return value


def resolve_arguments(step: PlanStep, results: dict[str, Any]) -> dict[str, Any]:
    """Build the final arguments of a step.

    Placeholders are substituted first. A reference that could not be resolved
    is dropped rather than sent as literal text. Afterwards every required
    argument the plan does not provide is taken from the output of the steps
    this step depends on, matched by field name. That is the dependency hand
    over: the first step produces ``level`` and the second step consumes it.
    """
    resolved = substitute_placeholders({k: v for k, v in step.arguments.items() if not k.startswith("__")}, results)
    resolved = {name: value for name, value in resolved.items() if not is_placeholder(value)}
    required = step.required_arguments()
    if not required:
        return resolved
    for name in required:
        if name in resolved:
            continue
        for dependency in step.depends_on:
            payload = results.get(dependency)
            if payload is None:
                continue
            value = _lookup_field(payload, name)
            if value is not None:
                resolved[name] = value
                break
    return resolved


def _is_retryable(error: BaseException) -> bool:
    if isinstance(error, TransientToolError):
        return error.reason not in NON_RETRYABLE
    return True


async def _run_step(step: PlanStep, arguments: dict[str, Any], executor: StepExecutor) -> StepOutcome:
    """Execute one step with a bounded retry and a timeout."""
    started = time.monotonic()
    attempts = 0
    last_error: BaseException | None = None
    for attempt in range(1, max(1, step.max_attempts) + 1):
        attempts = attempt
        try:
            result = await asyncio.wait_for(executor(step, arguments), timeout=step.timeout_seconds)
            return StepOutcome(
                step_id=step.step_id,
                tool=step.tool,
                status=STATUS_COMPLETED,
                result=result,
                duration_ms=int((time.monotonic() - started) * 1000),
                attempts=attempts,
            )
        except asyncio.TimeoutError as error:
            last_error = TransientToolError(f"tool call timed out after {step.timeout_seconds}s", "timeout")
        except BaseException as error:  # noqa: BLE001 - the executor may raise anything
            last_error = error
            if not _is_retryable(error):
                break
        if attempt < max(1, step.max_attempts):
            await asyncio.sleep(min(0.05 * (2 ** (attempt - 1)), 1.0))
    message = str(last_error) if last_error else "unknown failure"
    reason = getattr(last_error, "reason", "")
    if reason == "question_required":
        status = STATUS_WAITING_INPUT
    else:
        status = STATUS_WAITING_APPROVAL if reason in {"approval_required", "circuit_open"} else STATUS_FAILED
    approval_id = getattr(last_error, "approval_id", None)
    question_id = getattr(last_error, "question_id", None)
    return StepOutcome(
        step_id=step.step_id,
        tool=step.tool,
        status=status,
        error=message[:500],
        duration_ms=int((time.monotonic() - started) * 1000),
        attempts=attempts,
        approval_id=approval_id,
        question_id=question_id,
    )


async def execute_plan(
    plan: Plan,
    executor: StepExecutor,
    results: dict[str, Any] | None = None,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> list[StepOutcome]:
    """Execute a plan, running independent steps in parallel.

    @param plan the steps to run
    @param executor the callable that performs one tool call
    @param results results of earlier steps, used to fill dependencies
    @param on_event optional sink notified as each step starts and finishes.
        It is awaited, so a sink that writes to a queue stays ordered per step
        and never blocks the orchestration on a slow consumer.
    @param should_cancel checked between dependency levels. A tool already in
        flight cannot be interrupted, but no new step starts after a cancel.
    @return one outcome per step, in plan order
    """
    collected: dict[str, Any] = dict(results or {})
    outcomes: dict[str, StepOutcome] = {}
    cancelled = False

    for level in topological_levels(plan):
        if should_cancel is not None and should_cancel():
            cancelled = True
            break
        # A step whose dependency failed is skipped rather than called.
        runnable: list[PlanStep] = []
        for step in level:
            failed_dependency = next(
                (
                    dependency
                    for dependency in step.depends_on
                    if outcomes.get(dependency) and outcomes[dependency].status != STATUS_COMPLETED
                ),
                None,
            )
            if failed_dependency is not None:
                outcomes[step.step_id] = StepOutcome(
                    step_id=step.step_id,
                    tool=step.tool,
                    status=STATUS_SKIPPED,
                    error=f"dependency {failed_dependency} did not complete",
                )
                continue
            runnable.append(step)

        if not runnable:
            continue

        async def run(step: PlanStep) -> StepOutcome:
            arguments = resolve_arguments(step, collected)
            if on_event is not None:
                await on_event({
                    "type": "step_started",
                    "step_id": step.step_id,
                    "tool": step.tool,
                    "agent_name": step.arguments.get("agent_name") if step.tool.startswith(("delegate", "spawn_agent")) else None,
                })
            outcome = await _run_step(step, arguments, executor)
            if on_event is not None:
                await on_event({
                    "type": "step_finished",
                    "step_id": step.step_id,
                    "tool": step.tool,
                    "status": outcome.status,
                    "duration_ms": outcome.duration_ms,
                    "attempts": outcome.attempts,
                    "error": outcome.error,
                    "agent_name": step.arguments.get("agent_name") if step.tool.startswith(("delegate", "spawn_agent")) else None,
                })
            return outcome

        level_outcomes = await asyncio.gather(*(run(step) for step in runnable))
        for step, outcome in zip(runnable, level_outcomes):
            outcomes[step.step_id] = outcome
            if outcome.status == STATUS_COMPLETED:
                collected[step.step_id] = outcome.result

    return [
        outcomes.get(
            step.step_id,
            StepOutcome(
                step.step_id, step.tool, STATUS_SKIPPED,
                error="run cancelled" if cancelled else "",
            ),
        )
        for step in plan.steps
    ]


def summarize(outcomes: list[StepOutcome]) -> str:
    """A short human readable summary, used for the Feishu reply."""
    if not outcomes:
        return "没有可执行的步骤"
    lines = []
    for outcome in outcomes:
        if outcome.status == STATUS_COMPLETED:
            lines.append(f"✅ {outcome.tool}（{outcome.duration_ms}ms）")
        elif outcome.status == STATUS_WAITING_APPROVAL:
            lines.append(f"⏸ {outcome.tool}：等待审批 — {outcome.error}")
        elif outcome.status == STATUS_WAITING_INPUT:
            lines.append(f"{outcome.tool}：等待回答 — {outcome.error}")
        elif outcome.status == STATUS_SKIPPED:
            lines.append(f"⏭ {outcome.tool}：已跳过 — {outcome.error}")
        else:
            lines.append(f"❌ {outcome.tool}：{outcome.error}")
    return "\n".join(lines)

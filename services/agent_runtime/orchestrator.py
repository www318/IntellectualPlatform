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
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from services.agent_runtime.tool_policy import ResourceScheduler, ToolPolicy, policy_for

#: ``{{step_id.field}}`` or ``{{step_id.nested.field}}``. A planner that emits
#: the single braced form is accepted too: the reference is unambiguous, and
#: rejecting it would send the literal text to the remote tool.
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}|\{\s*([A-Za-z0-9_.-]+)\s*\}")

STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"
STATUS_WAITING_APPROVAL = "waiting_approval"
STATUS_WAITING_INPUT = "waiting_input"
#: 动作可能已经生效，但平台无法确认结果。它既不是「失败」（会诱发重试），
#: 也不是「成功」（会误导后续步骤直接依赖结果），必须单独成态。
STATUS_UNCERTAIN = "uncertain"

#: 同层并行的默认上限，可用 IPX_RUN_MAX_PARALLEL 覆盖。
DEFAULT_MAX_PARALLEL = 8

_RESULT_SECRET = re.compile(
    r'(?i)("?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|secret|password|authorization|cookie)"?\s*[:=]\s*)'
    r'("[^"\n]*"|[^,\s}]+)'
)
_BEARER_SECRET = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/-]+=*")


def tool_result_summary(value: Any, limit: int = 480) -> str:
    """Bound and redact a tool receipt before exposing it in run events."""
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        text = str(value)
    text = _RESULT_SECRET.sub(r"\1[已隐藏]", text)
    text = _BEARER_SECRET.sub(r"\1[已隐藏]", text)
    return text[:limit] + ("…" if len(text) > limit else "")


def tool_result_for_planning(tool_name: str, value: Any, limit: int = 1600) -> str:
    """Return the part of a receipt a replanning model needs.

    A completed browser task receipt can be tens of kilobytes because every
    ``read_page``/``click`` result repeats the full element tree.  Slicing the
    raw JSON therefore only shows the *initial* page, hiding the final
    snapshot and the ``verify`` outcome that the next round must judge.  For
    this one tool, keep the compact task status, per-step outcomes, and the
    last observed page text before applying the usual size bound.
    """
    if tool_name == "browser_task_get_result" and isinstance(value, dict):
        return tool_result_summary(_browser_task_plan_digest(value), limit=limit)
    return tool_result_summary(value, limit=limit)


def _as_mapping(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return None
        if isinstance(parsed, dict):
            return parsed
    return None


def _browser_task_plan_digest(value: dict[str, Any]) -> dict[str, Any]:
    """Compact a ``browser_task_get_result`` receipt without losing its end state."""
    task = value.get("result") if isinstance(value.get("result"), dict) else {}
    steps: list[dict[str, Any]] = []
    last_snapshot: dict[str, Any] | None = None
    for raw in value.get("steps") or []:
        if not isinstance(raw, dict):
            continue
        output = _as_mapping(raw.get("output"))
        item: dict[str, Any] = {
            "sequence": raw.get("sequence"),
            "action": raw.get("action"),
            "status": raw.get("status"),
        }
        if raw.get("lastError"):
            item["lastError"] = raw["lastError"]
        if output:
            if output.get("status"):
                item["result"] = output["status"]
            text = output.get("text")
            if not isinstance(text, str):
                snapshot = output.get("snapshot")
                text = snapshot.get("text") if isinstance(snapshot, dict) else None
            if isinstance(text, str) and text:
                # The last snapshot is intentionally placed before the step
                # list in the digest so a tight budget can never hide it.
                last_snapshot = {
                    "sequence": raw.get("sequence"),
                    "action": raw.get("action"),
                    "text": text,
                }
        steps.append(item)

    digest: dict[str, Any] = {
        "status": value.get("status") or task.get("status"),
        "error": value.get("error") or task.get("error"),
        "task_id": task.get("id"),
        "task": {
            key: task.get(key)
            for key in (
                "status",
                "error",
                "completedSteps",
                "totalSteps",
                "failedSteps",
                "currentStep",
            )
            if task.get(key) is not None
        },
    }
    if last_snapshot is not None:
        digest["last_page_snapshot"] = last_snapshot
    digest["steps"] = steps
    return digest


#: Failures that must not be retried: a decision was made, not a hiccup.
NON_RETRYABLE = {
    "approval_required", "circuit_open", "unauthorized", "forbidden", "uncertain",
    # 提问是等待用户输入，不是瞬时故障；重试只会生成重复的问题。
    "question_required",
    # Sandbox limits are deterministic: retrying would only burn more budget.
    "budget_exceeded", "result_too_large",
    # 设备离线或超时不会因为立刻重试就好转，重试只会把同一次本地调用发三遍。
    "device_unavailable",
    # 补丁拒绝是确定性的匹配结果，重复提交同一份 patch 只会得到同一个结论。
    "tool_rejected",
    # 插件声明式拒绝是确定性决策，重试不会改变结论。
    "plugin_denied",
    "policy_denied", "not_found", "stale_observation",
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
    #: 工具目录延迟加载的可解释信息：名额、延迟数量、命中依据与省略数。
    #: 只含工具名与计数，不含参数，因此可以安全写入运行事件。
    tool_search: dict[str, Any] = field(default_factory=dict)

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
        # 列表下标：搜索结果常用 ``results.0.path`` 指向第一条命中。
        if isinstance(current, list):
            if not part.isdigit():
                return None
            index = int(part)
            if index >= len(current):
                return None
            current = current[index]
            continue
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
        # A JSON document often needs an identifier *inside* a string, e.g. the
        # evidence ids in a published QA verdict. Keep the whole-value branch
        # above (it preserves numbers, booleans and objects), and also expand
        # placeholders embedded in a longer string without changing text that
        # has no resolved placeholder.
        def replace(placeholder: re.Match[str]) -> str:
            reference = placeholder.group(1) or placeholder.group(2)
            step_id, _, field_path = reference.partition(".")
            payload = results.get(step_id)
            if payload is None:
                return placeholder.group(0)
            resolved = _lookup_field(payload, field_path) if field_path else payload
            if resolved is None:
                return placeholder.group(0)
            if isinstance(resolved, str):
                return resolved
            return json.dumps(resolved, ensure_ascii=False, separators=(",", ":"))

        return PLACEHOLDER.sub(replace, value)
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
    # 空的必需参数等于没提供：清掉后仍按依赖交接补齐，否则会把空串发下去，
    # 工具只能报"argument 'x' is required"，这一轮就白跑了。
    for name in required:
        value = resolved.get(name)
        if isinstance(value, str) and not value.strip():
            resolved.pop(name, None)
    for name in required:
        if name in resolved:
            continue
        for dependency in step.depends_on:
            payload = results.get(dependency)
            if payload is None:
                continue
            value = _lookup_field(payload, name)
            if value is None:
                # 搜索/列目录的结果是列表，字段在第一项里：这也是"依赖交接"
                # 的一种形态，比把空串发给工具更接近用户意图。
                for prefix in ("results", "entries", "items", "files"):
                    value = _lookup_field(payload, f"{prefix}.0.{name}")
                    if value is not None:
                        break
            if value is not None and not (isinstance(value, str) and not value.strip()):
                resolved[name] = value
                break
    return resolved


def _is_retryable(error: BaseException) -> bool:
    if isinstance(error, TransientToolError):
        return error.reason not in NON_RETRYABLE
    return True


def default_max_parallel() -> int:
    """How many tools may run at once, unless the caller asks for another cap.

    A plan can be wide (many independent reads); the host still needs a ceiling
    so one run cannot take every connection. Configurable, but clamped: a zero
    or absurd value would either deadlock the scheduler or defeat the limit.
    """
    raw = os.getenv("IPX_RUN_MAX_PARALLEL", "")
    try:
        value = int(raw) if raw.strip() else DEFAULT_MAX_PARALLEL
    except ValueError:
        return DEFAULT_MAX_PARALLEL
    return max(1, min(value, 32))


async def _run_step(
    step: PlanStep, arguments: dict[str, Any], executor: StepExecutor,
    policy: ToolPolicy | None = None,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> StepOutcome:
    """Execute one step with a bounded retry and a timeout."""
    started = time.monotonic()
    attempts = 0
    last_error: BaseException | None = None
    policy = policy or policy_for(step.tool, arguments)
    max_attempts = min(3, max(1, step.max_attempts)) if policy.retry_safe else 1
    for attempt in range(1, max_attempts + 1):
        if should_cancel is not None and should_cancel():
            return StepOutcome(step.step_id, step.tool, STATUS_SKIPPED, error="run cancelled", attempts=attempts)
        attempts = attempt
        try:
            result = await asyncio.wait_for(executor(step, arguments), timeout=step.timeout_seconds)
            receipt = result.get("_ipx_execution") if isinstance(result, dict) else None
            if isinstance(receipt, dict) and receipt.get("outcome") == "unknown":
                raise TransientToolError("操作结果未知，请重新观察目标状态后再决定是否继续", "uncertain")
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
        except asyncio.CancelledError:
            raise
        except Exception as error:
            last_error = error
            if not _is_retryable(error):
                break
        if attempt < max_attempts:
            delay = min(0.05 * (2 ** (attempt - 1)), 1.0)
            if on_event is not None:
                await on_event({
                    "type": "step_recovery", "step_id": step.step_id, "tool": step.tool,
                    "reason": "retry", "attempt": attempt, "next_attempt": attempt + 1,
                    "max_attempts": max_attempts, "delay_ms": int(delay * 1000),
                    # 只有可安全重放的调用才走到这里，重试前无需重新观察；
                    # 写操作与桌面动作根本不会进入重试分支。
                    "requires_observation": False,
                    "detail": "只读工具暂时失败，正在重试",
                })
            await asyncio.sleep(delay)
    message = str(last_error) if last_error else "unknown failure"
    reason = getattr(last_error, "reason", "")
    # 写操作、桌面动作或结果未知的调用停手：动作可能已经生效，重放等于做第二次。
    # 这一条同时决定步骤状态——它不能记成普通失败，否则界面会显示「重试即可」。
    needs_observation = reason == "uncertain" or (
        not policy.retry_safe and reason not in NON_RETRYABLE
    )
    if on_event is not None and needs_observation:
        await on_event({
            "type": "step_recovery", "step_id": step.step_id, "tool": step.tool,
            "reason": "observe_before_retry", "attempt": attempts, "next_attempt": None,
            "max_attempts": max_attempts, "delay_ms": 0,
            "requires_observation": True,
            "detail": "操作可能已生效，已停止自动重试；请先核实目标状态",
        })
    if reason == "question_required":
        status = STATUS_WAITING_INPUT
    elif reason in {"approval_required", "circuit_open"}:
        status = STATUS_WAITING_APPROVAL
    elif needs_observation:
        status = STATUS_UNCERTAIN
    else:
        status = STATUS_FAILED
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
    replayed: dict[str, Any] | None = None,
    max_parallel: int | None = None,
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
    @param replayed results of steps this run already completed, keyed by
        step id. A resumed run (after an approval) replays them instead of
        calling the tool again, so an approved or already executed step never
        runs twice. No events are emitted for replayed steps: their original
        events are already in ``run_events``.
    @param max_parallel how many tools may run at once; ``None`` uses
        ``IPX_RUN_MAX_PARALLEL``, which defaults to 8.
    @return one outcome per step, in plan order
    """
    collected: dict[str, Any] = dict(results or {})
    outcomes: dict[str, StepOutcome] = {}
    cancelled = False
    scheduler = ResourceScheduler(max_parallel or default_max_parallel())

    # A resumed plan starts with the steps that already completed in this run:
    # their results are reused, and a dependent step still receives the value it
    # expects through ``collected``.
    for step in plan.steps:
        if replayed and step.step_id in replayed:
            outcomes[step.step_id] = StepOutcome(
                step_id=step.step_id,
                tool=step.tool,
                status=STATUS_COMPLETED,
                result=replayed[step.step_id],
            )
            collected[step.step_id] = replayed[step.step_id]

    for level in topological_levels(plan):
        if should_cancel is not None and should_cancel():
            cancelled = True
            break
        # A step whose dependency failed is skipped rather than called.
        runnable: list[PlanStep] = []
        for step in level:
            if step.step_id in outcomes:
                # Replayed from a completed call: nothing to execute.
                continue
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

        async def run_admitted(step: PlanStep, policy: ToolPolicy) -> StepOutcome:
            arguments = resolve_arguments(step, collected)
            if should_cancel is not None and should_cancel():
                return StepOutcome(step.step_id, step.tool, STATUS_SKIPPED, error="run cancelled")
            if on_event is not None:
                await on_event({
                    "type": "step_started",
                    "step_id": step.step_id,
                    "tool": step.tool,
                    "agent_name": step.arguments.get("agent_name") if step.tool.startswith(("delegate", "spawn_agent")) else None,
                })
            outcome = await _run_step(step, arguments, executor, policy, on_event, should_cancel)
            if on_event is not None:
                await on_event({
                    "type": "step_finished",
                    "step_id": step.step_id,
                    "tool": step.tool,
                    "status": outcome.status,
                    "duration_ms": outcome.duration_ms,
                    "attempts": outcome.attempts,
                    "error": outcome.error,
                    "result_summary": tool_result_summary(outcome.result) if outcome.status == STATUS_COMPLETED else "",
                    "agent_name": step.arguments.get("agent_name") if step.tool.startswith(("delegate", "spawn_agent")) else None,
                })
            return outcome

        async def run(step: PlanStep) -> StepOutcome:
            policy = policy_for(step.tool, resolve_arguments(step, collected))
            async with scheduler.acquire(policy):
                return await run_admitted(step, policy)

        tasks = [asyncio.create_task(run(step)) for step in runnable]
        try:
            level_outcomes = await asyncio.gather(*tasks)
        except BaseException:
            # A failed event sink or caller cancellation must not leave siblings
            # running after the run has already returned to its owner.
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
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

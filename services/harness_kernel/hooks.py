"""Typed extension points: observers, ordered transformers and policy decisions.

Only four cross-cutting points exist. Everything else stays a Port call: hooks
are for audit, policy, prompt expansion and similar behaviour that must wrap the
kernel loop, not a general event bus.

Each point declares its version, which hook kinds it accepts, the default
timeout, the error policy and the audit event name. Rules:

* observers are read-only: their return value is ignored and their failures are
  isolated so a broken listener cannot fail a run;
* transformers run in ``(priority, registration order)`` and the output of one
  becomes the input of the next; the payload must keep the point's payload type;
* decisions can only *deny*: authorisation remains owned by the kernel policy
  and approval gates, so only kernel-registered hooks may decide, and an
  ordinary plugin cannot grant what the kernel denied;
* a denied call skips transformers entirely, so no side effect happens after a
  refusal.

Timeouts apply to async handlers; sync handlers run inline (they cannot be
interrupted) and are expected to be trivial.
"""
from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Mapping

from .contracts import Answer, ContractError, RunRequest, StepOutcome

PAYLOAD_VERSION = "v1"


class ExtensionPoint(str, Enum):
    RUN_BEFORE_START = "run.before_start"
    TOOL_BEFORE_EXECUTE = "tool.before_execute"
    TOOL_AFTER_EXECUTE = "tool.after_execute"
    ANSWER_BEFORE_EMIT = "answer.before_emit"


class HookKind(str, Enum):
    OBSERVER = "observer"
    TRANSFORMER = "transformer"
    DECISION = "decision"


@dataclass(frozen=True, slots=True)
class ExtensionPointSpec:
    point: ExtensionPoint
    version: str
    kinds: frozenset[HookKind]
    timeout_ms: int
    error_policy: str  # "isolate" | "fail"
    audit_event: str


def _spec(
    point: ExtensionPoint,
    *,
    kinds: frozenset[HookKind],
    timeout_ms: int,
    error_policy: str,
) -> ExtensionPointSpec:
    return ExtensionPointSpec(
        point=point,
        version=PAYLOAD_VERSION,
        kinds=kinds,
        timeout_ms=timeout_ms,
        error_policy=error_policy,
        audit_event=f"execution.hook.{point.value}",
    )


EXTENSION_POINTS: Mapping[ExtensionPoint, ExtensionPointSpec] = {
    ExtensionPoint.RUN_BEFORE_START: _spec(
        ExtensionPoint.RUN_BEFORE_START,
        kinds=frozenset({HookKind.OBSERVER, HookKind.TRANSFORMER}),
        timeout_ms=2000,
        error_policy="fail",
    ),
    ExtensionPoint.TOOL_BEFORE_EXECUTE: _spec(
        ExtensionPoint.TOOL_BEFORE_EXECUTE,
        kinds=frozenset({HookKind.OBSERVER, HookKind.DECISION, HookKind.TRANSFORMER}),
        timeout_ms=2000,
        error_policy="fail",
    ),
    ExtensionPoint.TOOL_AFTER_EXECUTE: _spec(
        ExtensionPoint.TOOL_AFTER_EXECUTE,
        kinds=frozenset({HookKind.OBSERVER, HookKind.TRANSFORMER}),
        timeout_ms=500,
        error_policy="isolate",
    ),
    ExtensionPoint.ANSWER_BEFORE_EMIT: _spec(
        ExtensionPoint.ANSWER_BEFORE_EMIT,
        kinds=frozenset({HookKind.OBSERVER, HookKind.TRANSFORMER}),
        timeout_ms=500,
        error_policy="isolate",
    ),
}


@dataclass(frozen=True, slots=True)
class RunStartPayload:
    """Input of ``run.before_start``; transform ``request`` via ``replace``."""

    run_id: str
    request: RunRequest


@dataclass(frozen=True, slots=True)
class ToolCallPayload:
    """Input of ``tool.before_execute``."""

    run_id: str
    step_id: str
    tool: str
    arguments: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolResultPayload:
    """Input of ``tool.after_execute``."""

    run_id: str
    step_id: str
    tool: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    outcome: StepOutcome | None = None


@dataclass(frozen=True, slots=True)
class AnswerPayload:
    """Input of ``answer.before_emit``."""

    run_id: str
    answer: Answer


@dataclass(frozen=True, slots=True)
class HookDecision:
    """A decision hook's verdict; ``None`` from a handler means "abstain"."""

    allowed: bool = True
    reason: str = ""

    @classmethod
    def deny(cls, reason: str) -> "HookDecision":
        return cls(allowed=False, reason=reason)


@dataclass(frozen=True, slots=True)
class HookFailure:
    hook: str
    error: str
    timed_out: bool = False


@dataclass(frozen=True, slots=True)
class HookDenial:
    hook: str
    reason: str


@dataclass(frozen=True, slots=True)
class HookOutcome:
    payload: Any
    allowed: bool = True
    denials: tuple[HookDenial, ...] = ()
    errors: tuple[HookFailure, ...] = ()
    ran: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class HookAuditEvent:
    point: ExtensionPoint
    hook: str
    kind: HookKind
    version: str
    audit_event: str
    outcome: str  # ok | error | timeout | denied
    duration_ms: int
    error: str = ""
    run_id: str = ""


AuditSink = Callable[[HookAuditEvent], "Awaitable[None] | None"]
HookHandler = Callable[[Any], Any]


class HookError(RuntimeError):
    """Base class for hook registration and execution failures."""


class HookRegistrationError(HookError):
    """The hook is not valid for its extension point."""


class HookExecutionError(HookError):
    """A fail-closed point could not complete its hook chain."""

    def __init__(self, point: ExtensionPoint, hook: str, cause: BaseException) -> None:
        super().__init__(f"{point.value} hook failed: {hook}: {cause}")
        self.point = point
        self.hook = hook
        self.cause = cause


@dataclass(frozen=True, slots=True)
class Hook:
    key: str
    point: ExtensionPoint
    kind: HookKind
    handler: HookHandler
    priority: int = 100
    timeout_ms: int | None = None
    kernel: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.point, ExtensionPoint):
            try:
                object.__setattr__(self, "point", ExtensionPoint(self.point))
            except ValueError as error:
                raise ContractError(f"unknown extension point: {self.point!r}") from error
        if self.key.strip() == "":
            raise ContractError("hook key must not be empty")


class HookRegistry:
    """Stores hooks, validates them against the point spec and orders them."""

    def __init__(self) -> None:
        self._hooks: dict[ExtensionPoint, list[Hook]] = {}

    def register(self, hook: Hook) -> None:
        spec = EXTENSION_POINTS[hook.point]
        if hook.kind not in spec.kinds:
            raise HookRegistrationError(
                f"{hook.point.value} does not accept {hook.kind.value} hooks: {hook.key}"
            )
        if hook.kind is HookKind.DECISION and not hook.kernel:
            raise HookRegistrationError(
                f"only kernel hooks may decide {hook.point.value}: {hook.key}"
            )
        if hook.timeout_ms is not None and hook.timeout_ms <= 0:
            raise HookRegistrationError(f"hook timeout must be positive: {hook.key}")
        bucket = self._hooks.setdefault(hook.point, [])
        if any(existing.key == hook.key for existing in bucket):
            raise HookRegistrationError(
                f"duplicate hook key at {hook.point.value}: {hook.key}"
            )
        bucket.append(hook)

    def hooks_at(self, point: ExtensionPoint) -> tuple[Hook, ...]:
        """Hooks in execution order: priority, then registration order."""
        return tuple(sorted(self._hooks.get(point, ()), key=lambda hook: hook.priority))

    def points(self) -> Mapping[ExtensionPoint, tuple[Hook, ...]]:
        return {point: self.hooks_at(point) for point in self._hooks}


class HookRunner:
    """Runs one extension point's chain and reports audits through a sink."""

    def __init__(self, registry: HookRegistry, *, audit: AuditSink | None = None) -> None:
        self._registry = registry
        self._audit = audit

    async def run_before_start(
        self, payload: RunStartPayload, *, audit: AuditSink | None = None,
    ) -> HookOutcome:
        return await self._apply(ExtensionPoint.RUN_BEFORE_START, payload, audit)

    async def tool_before_execute(
        self, payload: ToolCallPayload, *, audit: AuditSink | None = None,
    ) -> HookOutcome:
        return await self._apply(ExtensionPoint.TOOL_BEFORE_EXECUTE, payload, audit)

    async def tool_after_execute(
        self, payload: ToolResultPayload, *, audit: AuditSink | None = None,
    ) -> HookOutcome:
        return await self._apply(ExtensionPoint.TOOL_AFTER_EXECUTE, payload, audit)

    async def answer_before_emit(
        self, payload: AnswerPayload, *, audit: AuditSink | None = None,
    ) -> HookOutcome:
        return await self._apply(ExtensionPoint.ANSWER_BEFORE_EMIT, payload, audit)

    async def apply(
        self, point: ExtensionPoint, payload: Any, *, audit: AuditSink | None = None,
    ) -> HookOutcome:
        return await self._apply(point, payload, audit)

    async def _apply(
        self, point: ExtensionPoint, payload: Any, audit: AuditSink | None,
    ) -> HookOutcome:
        spec = EXTENSION_POINTS[point]
        hooks = self._registry.hooks_at(point)
        sink = audit or self._audit
        errors: list[HookFailure] = []
        ran: list[str] = []

        async def record(hook: Hook, status: str, duration_ms: int, error: str = "") -> None:
            if sink is not None:
                event = HookAuditEvent(
                    point=point,
                    hook=hook.key,
                    kind=hook.kind,
                    version=spec.version,
                    audit_event=spec.audit_event,
                    outcome=status,
                    duration_ms=duration_ms,
                    error=error,
                    run_id=str(getattr(payload, "run_id", "")),
                )
                try:
                    result = sink(event)
                    if inspect.isawaitable(result):
                        # Audit must never break the run; fire and forget is not
                        # available outside an event loop, so await it inline.
                        await result
                except Exception:
                    pass

        for hook in (item for item in hooks if item.kind is HookKind.OBSERVER):
            _, failure, elapsed = await self._invoke(hook, payload)
            ran.append(hook.key)
            if failure is not None:
                errors.append(failure)
                await record(hook, "timeout" if failure.timed_out else "error", elapsed, failure.error)
                continue  # observers are always isolated
            await record(hook, "ok", elapsed)

        denials: list[HookDenial] = []
        for hook in (item for item in hooks if item.kind is HookKind.DECISION):
            result, failure, elapsed = await self._invoke(hook, payload)
            ran.append(hook.key)
            if failure is not None:
                await self._fail_closed(spec, hook, failure, errors, record, elapsed)
                continue
            if result is None:
                await record(hook, "ok", elapsed)
                continue
            if not isinstance(result, HookDecision):
                failure = HookFailure(hook.key, "decision hooks must return HookDecision")
                await self._fail_closed(spec, hook, failure, errors, record, elapsed)
                continue
            if not result.allowed:
                denials.append(HookDenial(hook.key, result.reason))
                await record(hook, "denied", elapsed)
                return HookOutcome(
                    payload=payload,
                    allowed=False,
                    denials=tuple(denials),
                    errors=tuple(errors),
                    ran=tuple(ran),
                )
            await record(hook, "ok", elapsed)

        current = payload
        for hook in (item for item in hooks if item.kind is HookKind.TRANSFORMER):
            result, failure, elapsed = await self._invoke(hook, current)
            ran.append(hook.key)
            if failure is not None:
                await self._fail_closed(spec, hook, failure, errors, record, elapsed)
                continue
            if result is None:
                await record(hook, "ok", elapsed)
                continue
            if not isinstance(result, type(payload)):
                failure = HookFailure(
                    hook.key,
                    f"transformer must return {type(payload).__name__}",
                )
                await self._fail_closed(spec, hook, failure, errors, record, elapsed)
                continue
            current = result
            await record(hook, "ok", elapsed)

        return HookOutcome(
            payload=current,
            allowed=True,
            denials=tuple(denials),
            errors=tuple(errors),
            ran=tuple(ran),
        )

    async def _fail_closed(
        self,
        spec: ExtensionPointSpec,
        hook: Hook,
        failure: HookFailure,
        errors: list[HookFailure],
        record: Callable[..., Awaitable[None]],
        elapsed: int,
    ) -> None:
        await record(hook, "timeout" if failure.timed_out else "error", elapsed, failure.error)
        if spec.error_policy == "fail":
            raise HookExecutionError(spec.point, hook.key, HookError(failure.error))
        errors.append(failure)

    async def _invoke(
        self, hook: Hook, payload: Any,
    ) -> tuple[Any, HookFailure | None, int]:
        timeout_ms = hook.timeout_ms or EXTENSION_POINTS[hook.point].timeout_ms
        started = time.perf_counter()
        try:
            result = hook.handler(payload)
            if inspect.isawaitable(result):
                result = await asyncio.wait_for(result, timeout_ms / 1000)
        except asyncio.TimeoutError:
            return None, HookFailure(hook.key, "timeout", timed_out=True), _elapsed(started)
        except Exception as error:
            return None, HookFailure(hook.key, str(error)), _elapsed(started)
        return result, None, _elapsed(started)


def _elapsed(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)

"""Ports implemented by plugins and consumed by the Harness kernel.

The kernel only talks to these protocols. Adapters in P1 map the existing
planner, tool runtime, retrieval and answer code onto them without changing
the public API.
"""
from __future__ import annotations

from typing import Any, AsyncIterator, Protocol, Sequence, runtime_checkable

from .contracts import (
    Answer,
    Evidence,
    ModelResult,
    RunEvent,
    RunRequest,
    Step,
    StepOutcome,
    ToolSpec,
)


@runtime_checkable
class EventSink(Protocol):
    """Persist a run event and push it to subscribers."""

    async def emit(self, event: RunEvent) -> None: ...


@runtime_checkable
class ModelPort(Protocol):
    def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ModelResult: ...

    def stream(
        self,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]: ...


@runtime_checkable
class AgentPort(Protocol):
    """Planning-style agent: the kernel owns the execution loop."""

    def plan(
        self,
        request: RunRequest,
        tools: Sequence[ToolSpec],
        context: str,
    ) -> Sequence[Step]: ...

    def compose(
        self,
        request: RunRequest,
        outcomes: Sequence[StepOutcome],
        context: str,
    ) -> Answer | None: ...


@runtime_checkable
class AgentRuntimePort(Protocol):
    """Opaque agent runtime (external harness): it owns its own loop."""

    async def execute(self, request: RunRequest, emit: EventSink) -> Answer: ...


@runtime_checkable
class ToolPort(Protocol):
    def list_tools(self, request: RunRequest) -> Sequence[ToolSpec]: ...

    def invoke(
        self,
        request: RunRequest,
        tool: str,
        arguments: dict[str, Any],
    ) -> Any: ...


@runtime_checkable
class RetrieverPort(Protocol):
    def retrieve(
        self,
        request: RunRequest,
        query: str,
        *,
        top_k: int = 5,
    ) -> Sequence[Evidence]: ...


@runtime_checkable
class AnswerPort(Protocol):
    def compose(
        self,
        request: RunRequest,
        question: str,
        evidence: Sequence[Evidence],
        outcomes: Sequence[StepOutcome],
    ) -> Answer: ...


@runtime_checkable
class ContextPort(Protocol):
    """Render planner context; the kernel treats the result as opaque text."""

    def build(self, request: RunRequest) -> str: ...


@runtime_checkable
class PolicyPort(Protocol):
    def allowed(
        self,
        request: RunRequest,
        tool: ToolSpec,
        arguments: dict[str, Any],
    ) -> bool: ...

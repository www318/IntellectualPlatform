"""Protocol fakes so a plugin can be contract-tested without a kernel run.

Each fake implements one Port from :mod:`ports`, records its calls and returns
the smallest valid value. ``isinstance(fake, SomePort)`` works because the Ports
are ``runtime_checkable``; that is the contract check a plugin author needs
before wiring anything into the facade.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Mapping, Sequence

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


@dataclass
class FakeModelPort:
    text: str = "ok"
    calls: list[dict[str, Any]] = field(default_factory=list)

    def complete(
        self, messages: Sequence[dict[str, str]], *,
        temperature: float | None = None, max_tokens: int | None = None,
    ) -> ModelResult:
        self.calls.append({
            "messages": list(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        })
        return ModelResult(text=self.text, model="fake")

    async def stream(
        self, messages: Sequence[dict[str, str]], *,
        temperature: float | None = None, max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        self.calls.append({"messages": list(messages), "stream": True})
        yield self.text


@dataclass
class FakeToolPort:
    tools: tuple[ToolSpec, ...] = ()
    results: Mapping[str, Any] = field(default_factory=dict)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def list_tools(self, request: RunRequest) -> Sequence[ToolSpec]:
        return self.tools

    def invoke(self, request: RunRequest, tool: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((tool, dict(arguments)))
        return self.results.get(tool, {"tool": tool, "ok": True})


@dataclass
class FakeAgentPort:
    plan_steps: tuple[Step, ...] = ()
    answer: Answer | None = None

    def plan(self, request: RunRequest, tools: Sequence[ToolSpec], context: str) -> Sequence[Step]:
        return self.plan_steps

    def compose(
        self, request: RunRequest, outcomes: Sequence[StepOutcome], context: str,
    ) -> Answer | None:
        return self.answer


@dataclass
class FakeAgentRuntimePort:
    answer: Answer = field(default_factory=lambda: Answer(text="ok"))

    async def execute(self, request: RunRequest, emit: Any) -> Answer:
        return self.answer


@dataclass
class FakeRetrieverPort:
    evidence: tuple[Evidence, ...] = ()
    calls: list[str] = field(default_factory=list)

    def retrieve(  # noqa: D401 - matches RetrieverPort
        self, request: RunRequest, query: str, *, top_k: int = 5,
    ) -> Sequence[Evidence]:
        self.calls.append(query)
        return self.evidence


@dataclass
class FakeAnswerPort:
    answer: Answer = field(default_factory=lambda: Answer(text="ok"))

    def compose(
        self, request: RunRequest, question: str,
        evidence: Sequence[Evidence], outcomes: Sequence[StepOutcome],
    ) -> Answer:
        return self.answer


@dataclass
class FakeContextPort:
    text: str = ""

    def build(self, request: RunRequest) -> str:
        return self.text


@dataclass
class FakePolicyPort:
    allow: bool = True

    def allowed(
        self, request: RunRequest, tool: ToolSpec, arguments: dict[str, Any],
    ) -> bool:
        return self.allow


@dataclass
class FakeEventSink:
    events: list[RunEvent] = field(default_factory=list)

    async def emit(self, event: RunEvent) -> None:
        self.events.append(event)

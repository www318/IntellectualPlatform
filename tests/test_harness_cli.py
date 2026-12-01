"""Standalone Harness CLI: L3 translation and the HTTP adapter contract."""
from __future__ import annotations

import io
import json

import pytest


class FakeClient:
    def __init__(self, pages: list[dict], details: list[dict]):
        self._pages = list(pages)
        self._details = list(details)
        self.questions: list[str] = []

    def create_run(self, question: str) -> dict:
        self.questions.append(question)
        return {"run_id": "run-1"}

    def get_events(self, run_id: str, after: int) -> dict:
        return self._pages.pop(0) if self._pages else {"events": [], "next_after": None}

    def get_run(self, run_id: str) -> dict:
        if len(self._details) > 1:
            return self._details.pop(0)
        return self._details[0] if self._details else {"status": "running"}


def _lines(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


def test_translate_event_maps_tools_usage_and_questions():
    from services.harness_cli import translate_event

    started = translate_event({
        "event_type": "execution.tool.started", "event_id": "e1",
        "payload": {"step_id": "s1", "tool": "knowledge_search"},
    })
    assert started == {
        "type": "tool_call", "call_id": "s1", "tool": "knowledge_search", "arguments": {},
    }

    failed = translate_event({
        "event_type": "execution.tool.failed",
        "payload": {"step_id": "s1", "tool": "knowledge_search", "error": "boom"},
    })
    assert failed == {
        "type": "tool_result", "call_id": "s1", "tool": "knowledge_search",
        "status": "failed", "result": None, "error": "boom",
    }

    usage = translate_event({
        "event_type": "execution.usage.reported",
        "payload": {"model": "m1", "prompt_tokens": 3, "completion_tokens": 4},
    })
    assert usage == {
        "type": "usage", "model": "m1", "prompt_tokens": 3, "completion_tokens": 4,
    }

    question = translate_event({
        "event_type": "execution.question.asked",
        "payload": {"question_id": "q1", "question": "用哪一年？"},
    })
    assert question == {"type": "message", "text": "用哪一年？"}

    assert translate_event({"event_type": "execution.plan.created", "payload": {}}) is None


def test_run_session_streams_tool_events_and_final_answer():
    from services.harness_cli import run_session

    client = FakeClient(
        pages=[{
            "events": [
                {"event_type": "execution.tool.started", "aggregate_version": 1,
                 "payload": {"step_id": "s1", "tool": "knowledge_search"}},
                {"event_type": "execution.tool.succeeded", "aggregate_version": 2,
                 "payload": {"step_id": "s1", "tool": "knowledge_search"}},
                {"event_type": "execution.usage.reported", "aggregate_version": 3,
                 "payload": {"model": "m1", "prompt_tokens": 3, "completion_tokens": 4}},
            ],
        }],
        details=[
            {"status": "running"},
            {"status": "succeeded", "answer": "final answer",
             "citations": [{"title": "doc"}]},
        ],
    )
    out = io.StringIO()
    code = run_session(
        io.StringIO('{"type": "run", "question": "hello"}\n'),
        out, client, sleep=lambda _seconds: None,
    )

    assert code == 0
    assert client.questions == ["hello"]
    assert [line["type"] for line in _lines(out)] == [
        "tool_call", "tool_result", "usage", "final",
    ]
    assert _lines(out)[-1]["answer"] == "final answer"
    assert _lines(out)[-1]["citations"] == [{"title": "doc"}]


def test_run_session_reports_failure_and_protocol_errors():
    from services.harness_cli import run_session

    failed = FakeClient(pages=[], details=[{"status": "failed", "error": "run exploded"}])
    out = io.StringIO()
    code = run_session(
        io.StringIO('{"type": "run", "question": "hello"}\n'),
        out, failed, sleep=lambda _seconds: None,
    )
    assert code == 2
    assert _lines(out) == [{"type": "error", "message": "run exploded"}]

    malformed_out = io.StringIO()
    code = run_session(io.StringIO("not json\n"), malformed_out, failed)
    assert code == 3
    assert _lines(malformed_out)[0]["type"] == "error"

    missing_question_out = io.StringIO()
    code = run_session(io.StringIO('{"type": "run"}\n'), missing_question_out, failed)
    assert code == 3


def test_http_client_uses_the_generic_harness_api():
    import httpx

    from services.harness_cli import HttpRunClient

    seen: list[tuple[str, str, dict | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((
            request.method,
            str(request.url),
            json.loads(request.content) if request.content else None,
            request.headers.get("authorization"),
        ))
        if request.method == "POST":
            return httpx.Response(201, json={"run_id": "run-9"})
        if request.url.path.endswith("/events"):
            return httpx.Response(200, json={"events": [], "next_after": None})
        return httpx.Response(200, json={"status": "running"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = HttpRunClient(
        "http://api.test/", "secret-token",
        agent_id="agent-1", knowledge_base_id="kb-1", http=http,
    )

    assert client.create_run("hello")["run_id"] == "run-9"
    client.get_events("run-9", 4)
    client.get_run("run-9")

    assert seen[0][0] == "POST"
    assert seen[0][1] == "http://api.test/api/harness/runs"
    assert seen[0][2] == {
        "question": "hello", "agent_id": "agent-1", "knowledge_base_id": "kb-1",
    }
    assert seen[0][3] == "Bearer secret-token"
    assert seen[1][1].startswith("http://api.test/api/harness/runs/run-9/events?")
    assert "after=4" in seen[1][1]
    assert "format=json" in seen[1][1]
    assert seen[2][1] == "http://api.test/api/harness/runs/run-9"


def test_http_client_surfaces_api_errors_and_main_requires_a_token():
    import httpx

    from services.harness_cli import HarnessCliError, HttpRunClient, main

    def rejected(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="forbidden")

    client = HttpRunClient(
        "http://api.test", "secret",
        http=httpx.Client(transport=httpx.MockTransport(rejected)),
    )
    with pytest.raises(HarnessCliError, match="403"):
        client.create_run("hello")

    out = io.StringIO()
    code = main(["--token", ""], stdin=io.StringIO(""), stdout=out)
    assert code == 3
    assert _lines(out)[0]["type"] == "error"

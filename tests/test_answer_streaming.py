"""答复流式输出：边生成边推 delta，结束时仍给结构化结果。"""
from __future__ import annotations

import asyncio

from services.api.routers.agent import _stream_completion


class StreamingClient:
    model = "fake-stream"

    def __init__(self, chunks: list[str], finish_reason: str = "stop", followups: list[str] | None = None) -> None:
        self.chunks = chunks
        self.finish_reason = finish_reason
        self.followups = followups or []
        self.calls = 0

    async def stream(self, messages, *, temperature=None, max_tokens=None, stats=None):
        self.calls += 1
        chunks = self.chunks if self.calls == 1 else self.followups
        for chunk in chunks:
            yield chunk
        if stats is not None:
            stats.update({
                "model": self.model,
                "prompt_tokens": 12,
                "completion_tokens": 7,
                "latency_ms": 30,
                "finish_reason": self.finish_reason if self.calls == 1 else "stop",
            })

    def complete(self, *args, **kwargs):  # pragma: no cover - 不应被调用
        raise AssertionError("streaming client must not fall back to complete")


class BlockingClient:
    model = "fake-blocking"

    def complete(self, messages, *, temperature=None, max_tokens=None):
        return type(
            "Result",
            (),
            {
                "text": "一次性答复",
                "model": self.model,
                "prompt_tokens": 3,
                "completion_tokens": 2,
                "latency_ms": 5,
            },
        )()


def _run(coro):
    return asyncio.run(coro)


def test_chunks_are_pushed_as_deltas_and_kept_as_the_final_text():
    events: list[dict] = []

    async def emit(event):
        events.append(event)

    result = _run(
        _stream_completion(
            StreamingClient(["你", "好"]), [{"role": "user", "content": "hi"}], emit,
            temperature=0.2, max_tokens=64, run_id="run-1",
        )
    )

    assert result.text == "你好"
    assert [event["text"] for event in events] == ["你", "好"]
    assert all(event["type"] == "delta" and event["run_id"] == "run-1" for event in events)
    # 用量来自 stream 的 stats，调用方不需要再自己统计。
    assert result.prompt_tokens == 12
    assert result.completion_tokens == 7
    assert result.latency_ms == 30


def test_empty_chunks_are_not_published():
    events: list[dict] = []

    async def emit(event):
        events.append(event)

    result = _run(
        _stream_completion(
            StreamingClient(["a", "", "b"]), [], emit,
            temperature=0.2, max_tokens=8, run_id="r",
        )
    )

    assert result.text == "ab"
    assert [event["text"] for event in events] == ["a", "b"]


def test_client_without_stream_falls_back_to_one_call():
    events: list[dict] = []

    async def emit(event):
        events.append(event)

    result = _run(
        _stream_completion(
            BlockingClient(), [], emit, temperature=0.2, max_tokens=8, run_id="r",
        )
    )

    assert result.text == "一次性答复"
    # 没有流式能力就保持原样：不伪造增量事件。
    assert events == []


def test_truncated_answer_is_continued_once():
    client = StreamingClient(
        ["pub fn sort(xs: &mut [u64]) {\n    let mut exp: u64 ="],
        finish_reason="length",
        followups=[" 1;\n}"],
    )
    events: list[dict] = []

    async def emit(event):
        events.append(event)

    result = _run(
        _stream_completion(client, [], emit, temperature=0.2, max_tokens=64, run_id="r")
    )

    assert client.calls == 2
    assert result.text.endswith("1;\n}")
    assert "被截断" not in result.text
    assert [event["text"] for event in events] == [
        "pub fn sort(xs: &mut [u64]) {\n    let mut exp: u64 =",
        " 1;\n}",
    ]
    assert result.finish_reason == "stop"


def test_still_truncated_answer_is_explicit_about_it():
    client = StreamingClient(
        ["let mut exp: u64 ="],
        finish_reason="length",
        followups=["仍然没写完"],
    )
    # 续写也撞上限：必须显式标注，不能把半段代码当完整答案。
    client.finish_reason = "length"

    async def emit(event):
        pass

    def run_once():
        return _run(_stream_completion(client, [], emit, temperature=0.2, max_tokens=64, run_id="r"))

    # 第一段与续写都返回 length：续写完成后 finish_reason 仍是 length。
    client.calls = 0
    original_stream = client.stream

    async def stream(messages, *, temperature=None, max_tokens=None, stats=None):
        async for chunk in original_stream(messages, temperature=temperature, max_tokens=max_tokens, stats=stats):
            yield chunk
        if stats is not None:
            stats["finish_reason"] = "length"

    client.stream = stream
    result = run_once()

    assert "回答达到本次输出上限" in result.text

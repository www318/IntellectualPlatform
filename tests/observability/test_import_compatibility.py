from __future__ import annotations

from contextlib import contextmanager


def test_api_app_imports_with_observability_package() -> None:
    import services.api.main  # noqa: F401


def test_historical_otel_imports_keep_their_signatures(monkeypatch) -> None:
    from services.observability import (
        extract_context,
        record_exception,
        setup_tracing,
        span,
        trace_headers,
    )
    from services.observability.otel import tracing

    assert callable(setup_tracing)
    assert callable(span)
    assert callable(record_exception)
    assert callable(trace_headers)
    assert callable(extract_context)

    events: list[tuple[str, object]] = []

    class FakeSpan:
        def set_attribute(self, key, value):
            events.append((key, value))

        def record_exception(self, error):
            events.append(("exception", error))

    class FakeTracer:
        @contextmanager
        def start_as_current_span(self, name, context=None):
            events.append(("start", name))
            yield FakeSpan()
            events.append(("end", name))

    monkeypatch.setattr(tracing, "_ENABLED", True)
    monkeypatch.setattr(tracing, "_TRACER", FakeTracer())
    error = ValueError("expected")
    with span("compat.test", {"ipx.value": 7}) as current:
        record_exception(current, error)

    assert events == [
        ("start", "compat.test"),
        ("ipx.value", 7),
        ("exception", error),
        ("end", "compat.test"),
    ]


def test_agent_trace_span_has_a_separate_namespace() -> None:
    from services.observability import agent_span
    from services.observability.agent import span as persisted_agent_span
    from services.observability.otel import span as otel_span

    assert agent_span is persisted_agent_span
    assert agent_span is not otel_span


def test_otel_propagation_helpers_are_safe_when_disabled(monkeypatch) -> None:
    from services.observability.otel import tracing

    monkeypatch.setattr(tracing, "_ENABLED", False)
    assert tracing.trace_headers() == {}
    assert tracing.extract_context("") is None

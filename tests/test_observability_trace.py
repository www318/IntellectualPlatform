"""OpenTelemetry 开关行为。

默认关闭时所有 API 必须是零开销 no-op；打开时 trace 上下文能注入到消息/
HTTP 头，并从 traceparent 恢复。测试不依赖 collector，也不修改全局 tracer
provider，避免影响其他用例。
"""
from __future__ import annotations

import pytest

from services import observability


def test_tracing_is_a_noop_by_default():
    assert not observability.enabled()
    with observability.span("ipx.test", {"ipx.value": 1}) as current:
        assert current is None
    assert observability.trace_headers() == {}
    assert observability.extract_context("00-abc-def-01") is None


def test_enabled_tracing_injects_and_extracts_trace_context(monkeypatch):
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider

    from services.observability.otel import tracing

    provider = TracerProvider()
    monkeypatch.setattr(tracing, "_ENABLED", True)
    monkeypatch.setattr(tracing, "_TRACER", provider.get_tracer("ipx-test"))

    with observability.span("ipx.test", {"ipx.tenant_id": "t1"}):
        headers = observability.trace_headers()

    assert "traceparent" in headers
    assert observability.extract_context(headers["traceparent"]) is not None


def test_record_exception_ignores_missing_span():
    observability.record_exception(None, RuntimeError("boom"))

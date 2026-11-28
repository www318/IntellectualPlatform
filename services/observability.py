"""OpenTelemetry wiring.

Tracing is **optional at runtime**: ``IPX_OTEL_ENABLED=false`` (the default) or
a missing SDK turns every call in this module into a no-op, so local
development and the test suite need no collector.

When enabled, the API exports spans over OTLP/HTTP to ``IPX_OTEL_ENDPOINT``
and auto-instruments FastAPI and httpx. Business code adds manual spans through
:func:`span`, which is where the useful attributes live: tenant, knowledge
base, step count, retrieval mode, tool name.

Trace propagation out of the platform happens through the ``traceparent``
header httpx already injects once instrumented, so an MCP call continues the
same trace on the remote server.
"""
from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Any, Iterator

logger = logging.getLogger("ipx.otel")

_ENABLED = False
_TRACER: Any = None


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def enabled() -> bool:
    return _ENABLED


def setup_tracing(app=None) -> bool:
    """Configure the tracer provider once. Returns whether tracing is active."""
    global _ENABLED, _TRACER
    if _ENABLED:
        return True
    if not _truthy(os.getenv("IPX_OTEL_ENABLED", "false")):
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        logger.warning("IPX_OTEL_ENABLED is set but the OpenTelemetry SDK is not installed; tracing disabled")
        return False

    service_name = os.getenv("IPX_OTEL_SERVICE_NAME", "ipx-api")
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    endpoint = os.getenv("IPX_OTEL_ENDPOINT", "").strip()
    if endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        except ImportError:
            logger.warning("OTLP exporter is not installed; spans stay in-process")
    else:
        logger.info("IPX_OTEL_ENDPOINT is empty; spans are created but not exported")
    trace.set_tracer_provider(provider)
    _TRACER = trace.get_tracer("ipx")
    _ENABLED = True

    if app is not None:
        try:
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

            FastAPIInstrumentor.instrument_app(app)
        except ImportError:
            logger.warning("FastAPI instrumentation is not installed")
    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        HTTPXClientInstrumentor().instrument()
    except ImportError:
        logger.warning("httpx instrumentation is not installed")
    logger.info("tracing enabled service=%s endpoint=%s", service_name, endpoint or "(none)")
    return True


@contextmanager
def span(name: str, attributes: dict[str, Any] | None = None, parent: Any = None) -> Iterator[Any]:
    """Start a span, or yield ``None`` when tracing is off.

    ``parent`` 是 ``extract_context()`` 返回的远端上下文；消息消费方用它把
    生产者的 trace 续接起来，而不是另起一条孤立链路。
    """
    if not _ENABLED or _TRACER is None:
        yield None
        return
    with _TRACER.start_as_current_span(name, context=parent) as current:
        for key, value in (attributes or {}).items():
            if value is None:
                continue
            try:
                current.set_attribute(key, value if isinstance(value, (str, bool, int, float)) else str(value))
            except Exception:  # a bad attribute must not break the request
                pass
        yield current


def trace_headers() -> dict[str, str]:
    """把当前 trace 上下文注入 HTTP/消息头；未启用时返回空字典。"""
    if not _ENABLED:
        return {}
    try:
        from opentelemetry.propagate import inject

        carrier: dict[str, str] = {}
        inject(carrier)
        return carrier
    except Exception:
        return {}


def extract_context(traceparent: str) -> Any:
    """从 ``traceparent`` 恢复父上下文；未启用或字段为空时返回 ``None``。"""
    if not _ENABLED or not traceparent:
        return None
    try:
        from opentelemetry.propagate import extract

        return extract({"traceparent": traceparent})
    except Exception:
        return None


def record_exception(current: Any, error: BaseException) -> None:
    if current is None:
        return
    try:
        current.record_exception(error)
    except Exception:
        pass

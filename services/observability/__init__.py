"""Stable observability API.

OpenTelemetry spans and persisted Agent spans have different lifecycles and
signatures. The package-level ``span`` remains the historical OpenTelemetry
helper; Agent persistence spans live under ``services.observability.agent``.
"""
from .agent import (
    SPAN_TYPES,
    AgentTraceContext,
    ensure_trace,
    new_trace_context,
    record_span,
    update_span_status,
)
from .agent import span as agent_span
from .otel import enabled, extract_context, record_exception, setup_tracing, span, trace_headers

__all__ = [
    # Historical OpenTelemetry API.
    "setup_tracing",
    "span",
    "record_exception",
    "trace_headers",
    "extract_context",
    "enabled",
    # Agent trace data and persistence API.
    "AgentTraceContext",
    "new_trace_context",
    "ensure_trace",
    "record_span",
    "update_span_status",
    "SPAN_TYPES",
    "agent_span",
]

"""OpenTelemetry helpers; optional and safe to use without an SDK/collector."""

from .tracing import (
    enabled,
    extract_context,
    record_exception,
    setup_tracing,
    span,
    trace_headers,
)

__all__ = [
    "enabled",
    "setup_tracing",
    "span",
    "record_exception",
    "trace_headers",
    "extract_context",
]

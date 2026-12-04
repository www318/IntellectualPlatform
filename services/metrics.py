"""Minimal Prometheus metrics registry.

No third-party client on purpose: the exposition format is trivial and keeping
it dependency-free means the same code runs in the API, the workers and the
test suite. Metrics are **per process**; Prometheus scrapes every replica via
DNS service discovery, which is the intended model.

Registered series:

* ``ipx_http_requests_total{method,route,status}`` — cardinality is bounded by
  using the route template, never the raw path;
* ``ipx_http_request_seconds`` — histogram, so ``histogram_quantile`` can
  compute p95 (a plain summary cannot);
* ``ipx_llm_tokens_total{purpose,model,kind}`` and ``ipx_llm_calls_total{purpose,status}``;
* ``ipx_web_search_provider_requests_total{provider,status}`` and
  ``ipx_web_search_provider_seconds{provider}`` for web search health and latency;
* ``ipx_web_search_engine_failures_total{provider,engine}`` for meta-search engine failures;
* ``ipx_browser_fetch_total{status,format}`` and ``ipx_browser_fetch_seconds{format}``;
* ``ipx_browser_action_total{status,action,risk}`` and ``ipx_browser_action_seconds{action}``;
* ``ipx_ratelimited_total``;
* ``ipx_outbox_pending`` is added by the scrape handler because it is state,
  not an event.
"""
from __future__ import annotations

import threading
from collections import defaultdict

_LOCK = threading.Lock()
_COUNTERS: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
_HISTOGRAMS: dict[tuple[str, tuple[tuple[str, str], ...]], dict[str, float]] = {}
_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)

#: Route templates are finite; raw paths are not. Anything else is bucketed.
UNMATCHED_ROUTE = "<unmatched>"


def _key(name: str, labels: dict[str, str] | None) -> tuple[str, tuple[tuple[str, str], ...]]:
    return name, tuple(sorted((labels or {}).items()))


def inc(name: str, labels: dict[str, str] | None = None, value: float = 1.0) -> None:
    with _LOCK:
        _COUNTERS[_key(name, labels)] += value


def observe(name: str, seconds: float, labels: dict[str, str] | None = None) -> None:
    """Record one observation in a cumulative histogram."""
    with _LOCK:
        entry = _HISTOGRAMS.setdefault(_key(name, labels), {
            "sum": 0.0, "count": 0.0, "buckets": [0.0] * len(_BUCKETS),
        })
        entry["sum"] += seconds
        entry["count"] += 1
        for index, bound in enumerate(_BUCKETS):
            if seconds <= bound:
                entry["buckets"][index] += 1


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _labels(pairs: tuple[tuple[str, str], ...], extra: tuple[tuple[str, str], ...] = ()) -> str:
    merged = pairs + extra
    if not merged:
        return ""
    return "{" + ",".join(f'{key}="{_escape(str(value))}"' for key, value in merged) + "}"


def render() -> str:
    """Prometheus text exposition of every registered series."""
    lines: list[str] = []
    with _LOCK:
        counters = dict(_COUNTERS)
        histograms = {key: {"sum": v["sum"], "count": v["count"], "buckets": list(v["buckets"])}
                      for key, v in _HISTOGRAMS.items()}

    emitted: set[str] = set()
    for (name, pairs), value in sorted(counters.items()):
        kind = "counter" if name.endswith("_total") else "gauge"
        if name not in emitted:
            lines.append(f"# TYPE {name} {kind}")
            emitted.add(name)
        lines.append(f"{name}{_labels(pairs)} {value:g}")
    for (name, pairs), entry in sorted(histograms.items()):
        if name not in emitted:
            lines.append(f"# TYPE {name} histogram")
            emitted.add(name)
        for bound, count in zip(_BUCKETS, entry["buckets"]):
            lines.append(f"{name}_bucket{_labels(pairs, (('le', f'{bound:g}'),))} {count:g}")
        lines.append(f"{name}_bucket{_labels(pairs, (('le', '+Inf'),))} {entry['count']:g}")
        lines.append(f"{name}_sum{_labels(pairs)} {entry['sum']:g}")
        lines.append(f"{name}_count{_labels(pairs)} {entry['count']:g}")
    return "\n".join(lines) + "\n"


def reset() -> None:
    with _LOCK:
        _COUNTERS.clear()
        _HISTOGRAMS.clear()

"""Rate limiting must be per tenant, fail-open, and observable."""
from __future__ import annotations

import services.metrics as metrics
from services.api import ratelimit


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, int] = {}
        self.expiring: list[str] = []

    def incr(self, key: str) -> int:
        self.values[key] = self.values.get(key, 0) + 1
        return self.values[key]

    def expire(self, key: str, seconds: int) -> None:
        self.expiring.append(key)


class BrokenRedis:
    def incr(self, key: str) -> int:
        raise ConnectionError("redis is down")


def _use(monkeypatch, client, limit: int = 3) -> None:
    monkeypatch.setattr(ratelimit, "_CLIENT", client)
    monkeypatch.setattr(ratelimit, "_CLIENT_TRIED", True)
    monkeypatch.setenv("IPX_RATE_LIMIT_PER_MINUTE", str(limit))
    monkeypatch.delenv("IPX_RATE_LIMIT_BURST", raising=False)


def test_requests_are_allowed_up_to_the_budget(monkeypatch):
    _use(monkeypatch, FakeRedis())
    results = [ratelimit.check("t1:1.2.3.4")[0] for _ in range(3)]
    assert results == [True, True, True]


def test_the_next_request_is_rejected_with_a_retry_delay(monkeypatch):
    _use(monkeypatch, FakeRedis())
    for _ in range(3):
        ratelimit.check("t1:1.2.3.4")
    allowed, remaining, retry_after = ratelimit.check("t1:1.2.3.4")
    assert allowed is False
    assert remaining == 0
    assert 0 < retry_after <= 60


def test_tenants_have_independent_budgets(monkeypatch):
    _use(monkeypatch, FakeRedis())
    for _ in range(3):
        ratelimit.check("t1:1.1.1.1")
    assert ratelimit.check("t1:1.1.1.1")[0] is False
    assert ratelimit.check("t2:1.1.1.1")[0] is True


def test_redis_outage_fails_open(monkeypatch):
    _use(monkeypatch, BrokenRedis())
    assert ratelimit.check("t1:1.2.3.4")[0] is True


def test_limit_zero_disables_the_limiter(monkeypatch):
    _use(monkeypatch, FakeRedis(), limit=0)
    assert all(ratelimit.check("t1:1.1.1.1")[0] for _ in range(50))


def test_burst_multiplies_the_budget(monkeypatch):
    _use(monkeypatch, FakeRedis(), limit=2)
    monkeypatch.setenv("IPX_RATE_LIMIT_BURST", "3")
    allowed = [ratelimit.check("t:1")[0] for _ in range(6)]
    assert allowed == [True] * 6


def test_health_and_metrics_are_exempt():
    assert ratelimit.is_exempt("/api/health")
    assert ratelimit.is_exempt("/api/health/ready")
    assert ratelimit.is_exempt("/metrics")
    assert not ratelimit.is_exempt("/api/knowledge-bases")


def test_metrics_render_prometheus_text_with_histogram_buckets():
    metrics.reset()
    metrics.inc("ipx_http_requests_total", {"method": "GET", "route": "/api/health", "status": "200"})
    metrics.observe("ipx_http_request_seconds", 0.2, {"route": "/api/health"})
    text = metrics.render()

    assert '# TYPE ipx_http_requests_total counter' in text
    assert 'ipx_http_requests_total{method="GET",route="/api/health",status="200"} 1' in text
    assert 'ipx_http_request_seconds_bucket{route="/api/health",le="0.25"} 1' in text
    assert 'ipx_http_request_seconds_bucket{route="/api/health",le="0.05"} 0' in text
    assert 'ipx_http_request_seconds_bucket{route="/api/health",le="+Inf"} 1' in text
    assert 'ipx_http_request_seconds_count{route="/api/health"} 1' in text


def test_route_labels_are_escaped():
    metrics.reset()
    metrics.inc("ipx_test_total", {"route": '/api/x"y'})
    assert 'route="/api/x\\"y"' in metrics.render()

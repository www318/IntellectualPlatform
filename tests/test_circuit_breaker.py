"""Shared circuit-breaker state (``services/agent_runtime/circuit_breaker.py``).

The module is used by ``mcp_gateway`` to publish and read MCP endpoint circuit
state. Without Redis it must degrade to an inert no-op; with Redis it must key
state per endpoint, honour the TTL, and never let Redis failures break tool calls.
No real Redis server is needed: the store's lazy ``_connect`` seam is replaced
with an in-memory fake.
"""
from __future__ import annotations

import json
import logging
import sys
import time
import types

import pytest

from services.agent_runtime import circuit_breaker as cb

ENDPOINT = "https://tools.example/mcp"
KEY = f"ipx:circuit:{ENDPOINT}"


class FakeRedis:
    """Small synchronous stand-in for ``redis.Redis`` with the three used calls."""

    def __init__(self, *, fail: bool = False, raw: dict[str, str] | None = None) -> None:
        self.data: dict[str, str] = dict(raw or {})
        self.calls: list[tuple] = []
        self.fail = fail

    def get(self, key: str):
        self.calls.append(("get", key))
        if self.fail:
            raise ConnectionError("redis down")
        return self.data.get(key)

    def set(self, key: str, value: str, ex=None):
        self.calls.append(("set", key, value, ex))
        if self.fail:
            raise ConnectionError("redis down")
        self.data[key] = value

    def delete(self, key: str):
        self.calls.append(("delete", key))
        if self.fail:
            raise ConnectionError("redis down")
        self.data.pop(key, None)


def _store(fake: FakeRedis, ttl_seconds: int = 300) -> cb.RedisCircuitStore:
    store = cb.RedisCircuitStore("redis://fake:6379/0", ttl_seconds=ttl_seconds)
    store._connect = lambda: fake  # instance attribute shadows the lazy Redis import
    return store


@pytest.fixture(autouse=True)
def _isolated_store(monkeypatch):
    monkeypatch.delenv("IPX_REDIS_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("IPX_CIRCUIT_TTL_SECONDS", raising=False)
    cb.reset_circuit_store()
    yield
    cb.reset_circuit_store()


def test_without_redis_the_store_is_a_cached_noop(monkeypatch):
    assert cb.redis_url() == ""
    store = cb.get_circuit_store()
    assert isinstance(store, cb.NullCircuitStore)
    assert store.shared is False
    assert cb.get_circuit_store() is store

    state = types.SimpleNamespace(
        endpoint_url=ENDPOINT, status="open", consecutive_failures=3,
        circuit_open_until=time.time() + 60, last_error="boom", last_checked_at=time.time(),
    )
    assert store.is_open(ENDPOINT) == 0.0
    assert store.record(state) is None
    assert store.describe(ENDPOINT) == {}
    assert store.clear(ENDPOINT) is None
    assert store.is_open(ENDPOINT) == 0.0


def test_redis_url_precedence_ttl_and_cache_reset(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://fallback:6379/0")
    assert cb.redis_url() == "redis://fallback:6379/0"
    fallback = cb.get_circuit_store()
    assert isinstance(fallback, cb.RedisCircuitStore)
    assert fallback.shared is True
    assert fallback.url == "redis://fallback:6379/0"
    assert fallback.ttl_seconds == 300
    assert cb.get_circuit_store() is fallback

    # IPX_REDIS_URL wins, is stripped, and only a reset picks the new settings up.
    monkeypatch.setenv("IPX_REDIS_URL", "  redis://primary:6379/0  ")
    assert cb.redis_url() == "redis://primary:6379/0"
    assert cb.get_circuit_store() is fallback
    cb.reset_circuit_store()
    primary = cb.get_circuit_store()
    assert isinstance(primary, cb.RedisCircuitStore)
    assert primary.url == "redis://primary:6379/0"
    assert primary.ttl_seconds == 300
    assert primary is not fallback

    monkeypatch.setenv("IPX_CIRCUIT_TTL_SECONDS", "120")
    cb.reset_circuit_store()
    assert cb.get_circuit_store().ttl_seconds == 120

    # Blank IPX_REDIS_URL falls back to REDIS_URL; both blank means the no-op store.
    monkeypatch.setenv("IPX_REDIS_URL", "   ")
    assert cb.redis_url() == "redis://fallback:6379/0"
    monkeypatch.setenv("REDIS_URL", "")
    assert cb.redis_url() == ""
    cb.reset_circuit_store()
    assert isinstance(cb.get_circuit_store(), cb.NullCircuitStore)


def test_redis_store_round_trips_state_per_endpoint_with_ttl():
    fake = FakeRedis()
    store = _store(fake, ttl_seconds=45)
    opened_at = time.time() + 120
    state = types.SimpleNamespace(
        endpoint_url=ENDPOINT,
        status="unhealthy",
        consecutive_failures=3,
        circuit_open_until=opened_at,
        last_error="E" * 700,
        last_checked_at=1700000000.5,
    )
    store.record(state)

    assert len(fake.calls) == 1
    method, key, raw, ex = fake.calls[0]
    assert method == "set"
    assert key == KEY
    assert ex == 45
    assert fake.data == {KEY: raw}
    payload = json.loads(raw)
    assert payload == {
        "status": "unhealthy",
        "consecutive_failures": 3,
        "circuit_open_until": opened_at,
        "last_error": "E" * 500,
        "last_checked_at": 1700000000.5,
    }

    # Open: remaining seconds until circuit_open_until, read from the endpoint's key.
    remaining = store.is_open(ENDPOINT)
    assert 110 < remaining <= 120
    assert fake.calls[-1] == ("get", KEY)
    assert store.describe(ENDPOINT) == payload
    assert store.is_open("https://other.example/mcp") == 0.0
    assert store.describe("https://other.example/mcp") == {}

    # Expired window reads as closed while the published detail stays inspectable.
    fake.data[KEY] = json.dumps({**payload, "circuit_open_until": time.time() - 5})
    assert store.is_open(ENDPOINT) == 0.0
    assert json.loads(fake.data[KEY])["status"] == "unhealthy"

    # A state object with only an endpoint fills safe defaults for missing fields.
    store.record(types.SimpleNamespace(endpoint_url="https://bare.example/mcp"))
    bare = json.loads(fake.data["ipx:circuit:https://bare.example/mcp"])
    assert bare == {
        "status": "UNKNOWN",
        "consecutive_failures": 0,
        "circuit_open_until": 0.0,
        "last_error": "",
        "last_checked_at": 0.0,
    }
    assert store.is_open("https://bare.example/mcp") == 0.0

    # Clear removes exactly that endpoint's state.
    store.clear(ENDPOINT)
    assert fake.calls[-1] == ("delete", KEY)
    assert KEY not in fake.data
    assert store.describe(ENDPOINT) == {}
    assert store.is_open(ENDPOINT) == 0.0
    assert "ipx:circuit:https://bare.example/mcp" in fake.data


def test_redis_store_tolerates_corrupt_state_and_swallows_redis_errors(caplog):
    key_for = cb.RedisCircuitStore._key
    corrupt = FakeRedis(raw={
        key_for(ENDPOINT): "{not json",
        key_for("https://list.example/mcp"): "[1, 2, 3]",
        key_for("https://scalar.example/mcp"): '"just-a-string"',
        key_for("https://number.example/mcp"): "42",
        key_for("https://null.example/mcp"): "null",
    })
    store = _store(corrupt)
    for endpoint in (
        ENDPOINT,
        "https://list.example/mcp",
        "https://scalar.example/mcp",
        "https://number.example/mcp",
        "https://null.example/mcp",
        "https://missing.example/mcp",
    ):
        assert store.is_open(endpoint) == 0.0, endpoint
        assert store.describe(endpoint) == {}, endpoint

    # A Redis outage on every operation is logged but never propagates.
    caplog.set_level(logging.WARNING, logger="ipx.circuit")
    down = _store(FakeRedis(fail=True))
    state = types.SimpleNamespace(
        endpoint_url=ENDPOINT, status="open", consecutive_failures=1,
        circuit_open_until=time.time() + 30, last_error="dial tcp: refused", last_checked_at=time.time(),
    )
    assert down.record(state) is None
    assert down.is_open(ENDPOINT) == 0.0
    assert down.describe(ENDPOINT) == {}
    assert down.clear(ENDPOINT) is None
    messages = [record.getMessage() for record in caplog.records if record.name == "ipx.circuit"]
    assert any("could not publish circuit state" in message for message in messages)
    assert any("circuit store unavailable" in message for message in messages)
    assert any("could not clear circuit state" in message for message in messages)


def test_redis_client_is_created_lazily_once_and_cached(monkeypatch):
    calls: list[tuple] = []
    client = object()

    def from_url(url, **kwargs):
        calls.append((url, kwargs))
        return client

    fake_module = types.SimpleNamespace(Redis=types.SimpleNamespace(from_url=from_url))
    monkeypatch.setitem(sys.modules, "redis", fake_module)

    store = cb.RedisCircuitStore("redis://fake:6379/0", ttl_seconds=60)
    assert store._client is None
    assert store._connect() is client
    assert store._connect() is client
    assert calls == [(
        "redis://fake:6379/0",
        {"decode_responses": True, "socket_timeout": 2, "socket_connect_timeout": 2},
    )]

    # A pre-injected client is used as-is and never reconnects.
    other = object()
    store._client = other
    assert store._connect() is other
    assert len(calls) == 1
    assert cb.RedisCircuitStore._key(ENDPOINT) == KEY
    assert cb.KEY_PREFIX == "ipx:circuit:"

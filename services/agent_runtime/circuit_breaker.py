"""Circuit breaker state shared across replicas.

``HealthTracker`` keeps circuit state in process memory, which is correct for a
single worker and wrong for every deployment that runs more than one: replica A
opens the circuit after three failures while replica B keeps hammering the dead
endpoint.

When ``IPX_REDIS_URL`` is configured the state is published to Redis under
``ipx:circuit:<endpoint>`` so every replica sees the same circuit. Without
Redis the store degrades to a no-op and the in-process tracker remains the only
source of truth — the platform still works, it just is not shared.
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

logger = logging.getLogger("ipx.circuit")

KEY_PREFIX = "ipx:circuit:"


class NullCircuitStore:
    """Used when no Redis is configured: never opens, never records."""

    shared = False

    def is_open(self, endpoint_url: str) -> float:
        return 0.0

    def record(self, state: Any) -> None:
        return None

    def describe(self, endpoint_url: str) -> dict[str, Any]:
        return {}

    def clear(self, endpoint_url: str) -> None:
        return None


class RedisCircuitStore:
    """Circuit state in Redis so all replicas agree on what is dead."""

    shared = True

    def __init__(self, url: str, ttl_seconds: int = 300) -> None:
        self.url = url
        self.ttl_seconds = ttl_seconds
        self._client = None

    def _connect(self):
        if self._client is None:
            import redis

            self._client = redis.Redis.from_url(self.url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)
        return self._client

    @staticmethod
    def _key(endpoint_url: str) -> str:
        return f"{KEY_PREFIX}{endpoint_url}"

    def _read(self, endpoint_url: str) -> dict[str, Any]:
        try:
            raw = self._connect().get(self._key(endpoint_url))
        except Exception as error:  # Redis down must not break tool calls
            logger.warning("circuit store unavailable: %s", error)
            return {}
        if not raw:
            return {}
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}

    def is_open(self, endpoint_url: str) -> float:
        """Seconds until the circuit closes, or 0 when it is closed."""
        state = self._read(endpoint_url)
        open_until = float(state.get("circuit_open_until") or 0)
        remaining = open_until - time.time()
        return remaining if remaining > 0 else 0.0

    def record(self, state: Any) -> None:
        payload = {
            "status": getattr(state, "status", "UNKNOWN"),
            "consecutive_failures": int(getattr(state, "consecutive_failures", 0) or 0),
            "circuit_open_until": float(getattr(state, "circuit_open_until", 0.0) or 0.0),
            "last_error": str(getattr(state, "last_error", ""))[:500],
            "last_checked_at": float(getattr(state, "last_checked_at", 0.0) or 0.0),
        }
        try:
            self._connect().set(
                self._key(getattr(state, "endpoint_url", "")),
                json.dumps(payload),
                ex=self.ttl_seconds,
            )
        except Exception as error:
            logger.warning("could not publish circuit state: %s", error)

    def describe(self, endpoint_url: str) -> dict[str, Any]:
        return self._read(endpoint_url)

    def clear(self, endpoint_url: str) -> None:
        try:
            self._connect().delete(self._key(endpoint_url))
        except Exception as error:
            logger.warning("could not clear circuit state: %s", error)


_STORE: NullCircuitStore | RedisCircuitStore | None = None


def redis_url() -> str:
    return (
        os.getenv("IPX_REDIS_URL", "").strip()
        or os.getenv("REDIS_URL", "").strip()
    )


def get_circuit_store() -> NullCircuitStore | RedisCircuitStore:
    global _STORE
    if _STORE is None:
        url = redis_url()
        _STORE = RedisCircuitStore(url, int(os.getenv("IPX_CIRCUIT_TTL_SECONDS", "300"))) if url else NullCircuitStore()
    return _STORE


def reset_circuit_store() -> None:
    global _STORE
    _STORE = None

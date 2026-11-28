"""Per-tenant HTTP rate limiting.

Fixed-window counters in Redis: one key per (scope, window). Counters are the
right tool here — a sliding window would need a sorted set per request and buys
nothing at this scale.

Failure policy is **fail-open**: if Redis is unreachable the request is allowed
and a warning is logged. Rate limiting must never take the API down with it.
Set ``IPX_RATE_LIMIT_PER_MINUTE=0`` to disable the middleware entirely.
"""
from __future__ import annotations

import logging
import os
import time

logger = logging.getLogger("ipx.ratelimit")

#: Paths that must stay reachable under load: probes and metrics.
EXEMPT_PREFIXES = ("/api/health", "/health", "/metrics", "/static", "/docs", "/openapi.json")


def limit_per_minute() -> int:
    try:
        return max(0, int(os.getenv("IPX_RATE_LIMIT_PER_MINUTE", "300")))
    except ValueError:
        return 300


def burst_multiplier() -> float:
    try:
        return max(1.0, float(os.getenv("IPX_RATE_LIMIT_BURST", "1.0")))
    except ValueError:
        return 1.0


def is_exempt(path: str) -> bool:
    return any(path.startswith(prefix) for prefix in EXEMPT_PREFIXES)


def _redis():
    url = os.getenv("IPX_REDIS_URL", "").strip() or os.getenv("REDIS_URL", "").strip()
    if not url:
        return None
    try:
        import redis

        return redis.Redis.from_url(url, decode_responses=True, socket_timeout=1, socket_connect_timeout=1)
    except Exception as error:  # driver missing or bad URL
        logger.warning("rate limiter disabled: %s", error)
        return None


_CLIENT = None
_CLIENT_TRIED = False


def client():
    global _CLIENT, _CLIENT_TRIED
    if not _CLIENT_TRIED:
        _CLIENT = _redis()
        _CLIENT_TRIED = True
    return _CLIENT


def check(scope: str, *, limit: int | None = None) -> tuple[bool, int, int]:
    """Return ``(allowed, remaining, retry_after_seconds)``.

    ``scope`` is normally ``"{tenant}:{client_ip}"`` so one tenant cannot
    exhaust another's budget.
    """
    limit = limit_per_minute() if limit is None else limit
    if limit <= 0:
        return True, limit, 0
    budget = int(limit * burst_multiplier())
    connection = client()
    if connection is None:
        return True, budget, 0
    window = int(time.time() // 60)
    key = f"ipx:rl:{scope}:{window}"
    try:
        used = connection.incr(key)
        if used == 1:
            connection.expire(key, 65)
        remaining = max(0, budget - int(used))
        if int(used) > budget:
            return False, 0, 60 - int(time.time() % 60)
        return True, remaining, 0
    except Exception as error:
        logger.warning("rate limiter unavailable, allowing request: %s", error)
        return True, budget, 0


def reset_client() -> None:
    global _CLIENT, _CLIENT_TRIED
    _CLIENT = None
    _CLIENT_TRIED = False

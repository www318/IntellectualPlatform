"""IPX 事件内核：统一信封、Outbox 投递、消费幂等。"""
from .envelope import DEAD_LETTER_TOPIC, TOPIC_BY_DOMAIN, EventEnvelope, utcnow
from .outbox import (
    DuplicateEventError,
    IdempotencyStore,
    Outbox,
    OutboxRecord,
    RelayReport,
    RetryPolicy,
    consumer_guard,
)

__all__ = [
    "DEAD_LETTER_TOPIC",
    "TOPIC_BY_DOMAIN",
    "DuplicateEventError",
    "EventEnvelope",
    "IdempotencyStore",
    "Outbox",
    "OutboxRecord",
    "RelayReport",
    "RetryPolicy",
    "consumer_guard",
    "utcnow",
]

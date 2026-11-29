from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from packages.event_core import EventEnvelope, IdempotencyStore, Outbox, RetryPolicy, consumer_guard
from packages.event_core.outbox import DuplicateEventError


def envelope(**overrides) -> EventEnvelope:
    values = dict(
        event_type="document.version.created",
        tenant_id="tenant-1",
        source="enterprise-core",
        aggregate_id="doc-1",
        aggregate_version=1,
        payload={"document_id": "doc-1"},
    )
    values.update(overrides)
    return EventEnvelope(**values)


def test_envelope_rejects_malformed_type_and_missing_scope():
    with pytest.raises(ValueError, match="event_type"):
        envelope(event_type="Document.Created")
    with pytest.raises(ValueError, match="unknown event domain"):
        envelope(event_type="billing.invoice.paid")
    with pytest.raises(ValueError, match="tenant_id"):
        envelope(tenant_id=" ")
    with pytest.raises(ValueError, match="aggregate_version"):
        envelope(aggregate_version=0)
    with pytest.raises(ValueError, match="timezone-aware"):
        envelope(occurred_at=datetime(2026, 1, 1))


def test_topic_dedupe_key_and_causation_chain():
    event = envelope()
    assert event.topic == "ipx.document.events"
    assert event.dedupe_key == "tenant-1:document.version.created:doc-1:1"

    derived = event.derive("document.version.indexed", {"document_id": "doc-1"})
    assert derived.event_id != event.event_id
    assert derived.causation_id == event.event_id
    assert derived.correlation_id == event.event_id
    assert derived.tenant_id == event.tenant_id


def test_payload_must_be_json_and_free_of_credentials():
    with pytest.raises(ValueError, match="credentials"):
        envelope(payload={"api_key": "sk-live"})
    with pytest.raises(ValueError, match="JSON serializable"):
        envelope(payload={"when": datetime(2026, 1, 1)})
    with pytest.raises(ValueError, match="exceeds 1 MiB"):
        envelope(payload={"blob": "x" * (1024 * 1024 + 1)})


def test_round_trip_is_lossless():
    event = envelope(correlation_id="corr-1", causation_id="cause-1", schema_version=2)
    restored = EventEnvelope.from_dict(json.loads(event.to_json()))
    assert restored.to_dict() == event.to_dict()


def test_outbox_publishes_once_and_dedupes_by_key():
    outbox = Outbox()
    event = envelope()
    first = outbox.add(event)
    assert outbox.add(event) is first
    with pytest.raises(DuplicateEventError):
        outbox.add(envelope(aggregate_version=1, payload={"document_id": "other"}))

    sent: list[EventEnvelope] = []
    report = outbox.publish_pending(sent.append)
    assert report.published == 1 and sent == [event]
    assert outbox.publish_pending(sent.append).published == 0
    assert outbox.uncommitted() == []


def test_outbox_retries_then_dead_letters():
    outbox = Outbox(retry=RetryPolicy(max_attempts=2, base_delay=10.0))
    start = datetime(2026, 1, 1, tzinfo=UTC)
    outbox.add(envelope(), now=start)

    def kafka_down(_event: EventEnvelope) -> None:
        raise ConnectionError("kafka unavailable")

    first = outbox.publish_pending(kafka_down, now=start)
    assert first.failed == 1 and first.dead_lettered == 0
    assert outbox.dead_letters == []

    second = outbox.publish_pending(kafka_down, now=start.replace(hour=1))
    assert second.dead_lettered == 1
    assert len(outbox.dead_letters) == 1
    assert "kafka unavailable" in outbox.dead_letters[0].last_error


def test_backoff_is_capped():
    policy = RetryPolicy(max_attempts=10, base_delay=1.0, max_delay=8.0, multiplier=2.0)
    assert [policy.delay(attempt) for attempt in (1, 2, 3, 4, 5)] == [1.0, 2.0, 4.0, 8.0, 8.0]


def test_consumer_idempotency_survives_retries_but_not_failures():
    store = IdempotencyStore()
    event = envelope()
    assert store.claim(event.dedupe_key) is True
    assert store.claim(event.dedupe_key) is False
    store.fail(event.dedupe_key)
    assert store.claim(event.dedupe_key) is True
    store.commit(event.dedupe_key)
    assert store.claim(event.dedupe_key) is False
    assert consumer_guard(store, [event]) == []

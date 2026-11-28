"""The outbox relay is what makes ``outbox_events`` a real event stream.

These tests pin the delivery contract: lease-based claiming, publisher-confirm
before acknowledgement, retry with backoff and dead-lettering, and the envelope
shape the ingestion worker already consumes.
"""
from __future__ import annotations

import json

from services.api import database
from services.outbox_relay import relay


class RecordingPublisher:
    def __init__(self, fail_times: int = 0) -> None:
        self.published: list[tuple[str, bytes, str]] = []
        self.fail_times = fail_times
        self.attempts = 0

    def publish(self, queue: str, body: bytes, message_id: str) -> None:
        self.attempts += 1
        if self.attempts <= self.fail_times:
            raise RuntimeError("broker unavailable")
        self.published.append((queue, body, message_id))


def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_URL", "")
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "outbox.db"))
    database.initialize()
    connection = database.connect()
    connection.execute("INSERT INTO tenants(id,name,slug) VALUES('t1','T','t1')")
    connection.commit()
    return connection


def _insert(connection, event_type="ipx.document.uploaded.v1", payload=None, event_id="e1"):
    connection.execute(
        "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
        "VALUES(?,?,'document','d1',?,?)",
        (event_id, "t1", event_type, json.dumps(payload or {"document_id": "d1", "version": 1})),
    )
    connection.commit()


def test_publishes_envelope_and_marks_the_row(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _insert(connection)
    publisher = RecordingPublisher()

    counters = relay.relay_once(connection, publisher, postgres=False, tables=(relay.OUTBOX_TABLE,))

    assert counters == {"delivered": 1, "failed": 0, "dead_lettered": 0}
    queue, body, message_id = publisher.published[0]
    assert queue == "ipx.document.events"
    assert message_id == "e1"
    envelope = json.loads(body)
    assert envelope["type"] == "ipx.document.uploaded.v1"
    assert envelope["tenant_id"] == "t1"
    assert envelope["data"] == {"document_id": "d1", "version": 1}
    assert envelope["trace_id"]
    row = connection.execute("SELECT published_at,next_attempt_at FROM outbox_events WHERE id='e1'").fetchone()
    assert row["published_at"]
    assert row["next_attempt_at"] is None


def test_delivered_row_is_not_published_twice(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _insert(connection)
    publisher = RecordingPublisher()
    relay.relay_once(connection, publisher, postgres=False, tables=(relay.OUTBOX_TABLE,))
    relay.relay_once(connection, publisher, postgres=False, tables=(relay.OUTBOX_TABLE,))
    assert len(publisher.published) == 1


def test_claim_leases_the_row_so_a_second_relay_skips_it(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _insert(connection)

    first = relay.claim_events(connection, relay.OUTBOX_TABLE, 10, 60, postgres=False)
    second = relay.claim_events(connection, relay.OUTBOX_TABLE, 10, 60, postgres=False)

    assert [record.id for record in first] == ["e1"]
    assert second == []


def test_failed_publish_is_retried_with_backoff(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _insert(connection)
    publisher = RecordingPublisher(fail_times=1)

    counters = relay.relay_once(connection, publisher, postgres=False, tables=(relay.OUTBOX_TABLE,))

    assert counters == {"delivered": 0, "failed": 1, "dead_lettered": 0}
    row = connection.execute(
        "SELECT publish_attempts,last_error,next_attempt_at,dead_lettered_at,published_at FROM outbox_events WHERE id='e1'"
    ).fetchone()
    assert row["publish_attempts"] == 1
    assert "broker unavailable" in row["last_error"]
    assert row["next_attempt_at"]
    assert row["dead_lettered_at"] is None
    assert row["published_at"] is None


def test_publish_is_dead_lettered_after_the_attempt_budget(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _insert(connection)
    connection.execute("UPDATE outbox_events SET publish_attempts=2 WHERE id='e1'")
    connection.commit()
    publisher = RecordingPublisher(fail_times=1)

    counters = relay.relay_once(
        connection, publisher, max_attempts=3, postgres=False, tables=(relay.OUTBOX_TABLE,)
    )

    assert counters == {"delivered": 0, "failed": 1, "dead_lettered": 1}
    row = connection.execute("SELECT dead_lettered_at,next_attempt_at FROM outbox_events WHERE id='e1'").fetchone()
    assert row["dead_lettered_at"]
    assert row["next_attempt_at"] is None
    # A dead-lettered row must never be claimed again.
    assert relay.claim_events(connection, relay.OUTBOX_TABLE, 10, 60, postgres=False) == []


def test_unknown_event_type_goes_to_the_configured_default_queue(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    monkeypatch.setenv("IPX_OUTBOX_DEFAULT_QUEUE", "ipx.unrouted")
    _insert(connection, event_type="ipx.something.else.v1")
    publisher = RecordingPublisher()

    relay.relay_once(connection, publisher, postgres=False, tables=(relay.OUTBOX_TABLE,))

    assert publisher.published[0][0] == "ipx.unrouted"


def test_routes_can_be_extended_from_the_environment(monkeypatch):
    monkeypatch.setenv("IPX_OUTBOX_ROUTES", json.dumps({"ipx.custom.v1": "ipx.custom.queue"}))
    assert relay.resolve_queue("ipx.custom.v1") == "ipx.custom.queue"
    assert relay.resolve_queue("ipx.document.uploaded.v1") == "ipx.document.events"


def test_feishu_outbox_rows_are_relayed_to_their_topic(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    connection.execute(
        "INSERT INTO feishu_outbox_events(id,tenant_id,inbox_event_id,topic,payload) VALUES('f1','t1','i1','ipx.agent.run',?)",
        (json.dumps({"question": "hi"}),),
    )
    connection.commit()
    publisher = RecordingPublisher()

    counters = relay.relay_once(connection, publisher, postgres=False, tables=(relay.FEISHU_OUTBOX_TABLE,))

    assert counters["delivered"] == 1
    assert publisher.published[0][0] == "ipx.agent.run"
    assert json.loads(publisher.published[0][1])["data"] == {"question": "hi"}

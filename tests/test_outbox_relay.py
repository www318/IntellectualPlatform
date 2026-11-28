"""The outbox relay is what makes ``outbox_events`` a real event stream.

These tests pin the delivery contract: lease-based claiming, publisher-confirm
before acknowledgement, retry with backoff and dead-lettering, and the envelope
shape the ingestion worker already consumes.
"""
from __future__ import annotations

import json
import uuid

from services.api import database
from services.outbox_relay import relay


TENANT = str(uuid.uuid4())
USER = str(uuid.uuid4())
DOC = str(uuid.uuid4())
EVENT = str(uuid.uuid4())
INBOX = str(uuid.uuid4())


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
    database.initialize()
    connection = database.connect()
    connection.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T', ?)", (TENANT, TENANT))
    connection.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'relay@example.test','Relay','x')",
        (USER, TENANT),
    )
    connection.commit()
    return connection


def _insert(connection, event_type="ipx.document.uploaded.v1", payload=None, event_id=None):
    event_id = event_id or EVENT
    connection.execute(
        "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
        "VALUES(?,?,'document',?,?,?)",
        (event_id, TENANT, DOC, event_type, json.dumps(payload or {"document_id": DOC, "version": 1})),
    )
    connection.commit()


def test_publishes_envelope_and_marks_the_row(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _insert(connection)
    publisher = RecordingPublisher()

    counters = relay.relay_once(connection, publisher, tables=(relay.OUTBOX_TABLE,))

    assert counters == {"delivered": 1, "failed": 0, "dead_lettered": 0}
    queue, body, message_id = publisher.published[0]
    assert queue == "ipx.document.events"
    assert message_id == EVENT
    envelope = json.loads(body)
    assert envelope["type"] == "ipx.document.uploaded.v1"
    assert envelope["tenant_id"] == TENANT
    assert envelope["data"] == {"document_id": DOC, "version": 1}
    assert envelope["trace_id"]
    row = connection.execute("SELECT published_at,next_attempt_at FROM outbox_events WHERE id=?", (EVENT,)).fetchone()
    assert row["published_at"]
    assert row["next_attempt_at"] is None


def test_delivered_row_is_not_published_twice(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _insert(connection)
    publisher = RecordingPublisher()
    relay.relay_once(connection, publisher, tables=(relay.OUTBOX_TABLE,))
    relay.relay_once(connection, publisher, tables=(relay.OUTBOX_TABLE,))
    assert len(publisher.published) == 1


def test_claim_leases_the_row_so_a_second_relay_skips_it(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _insert(connection)

    first = relay.claim_events(connection, relay.OUTBOX_TABLE, 10, 60)
    second = relay.claim_events(connection, relay.OUTBOX_TABLE, 10, 60)

    assert [record.id for record in first] == [EVENT]
    assert second == []


def test_failed_publish_is_retried_with_backoff(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _insert(connection)
    publisher = RecordingPublisher(fail_times=1)

    counters = relay.relay_once(connection, publisher, tables=(relay.OUTBOX_TABLE,))

    assert counters == {"delivered": 0, "failed": 1, "dead_lettered": 0}
    row = connection.execute(
        "SELECT publish_attempts,last_error,next_attempt_at,dead_lettered_at,published_at FROM outbox_events WHERE id=?",
        (EVENT,)
    ).fetchone()
    assert row["publish_attempts"] == 1
    assert "broker unavailable" in row["last_error"]
    assert row["next_attempt_at"]
    assert row["dead_lettered_at"] is None
    assert row["published_at"] is None


def test_publish_is_dead_lettered_after_the_attempt_budget(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    _insert(connection)
    connection.execute("UPDATE outbox_events SET publish_attempts=2 WHERE id=?", (EVENT,))
    connection.commit()
    publisher = RecordingPublisher(fail_times=1)

    counters = relay.relay_once(
        connection, publisher, max_attempts=3, tables=(relay.OUTBOX_TABLE,)
    )

    assert counters == {"delivered": 0, "failed": 1, "dead_lettered": 1}
    row = connection.execute("SELECT dead_lettered_at,next_attempt_at FROM outbox_events WHERE id=?", (EVENT,)).fetchone()
    assert row["dead_lettered_at"]
    assert row["next_attempt_at"] is None
    # A dead-lettered row must never be claimed again.
    assert relay.claim_events(connection, relay.OUTBOX_TABLE, 10, 60) == []


def test_unknown_event_type_goes_to_the_configured_default_queue(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    monkeypatch.setenv("IPX_OUTBOX_DEFAULT_QUEUE", "ipx.unrouted")
    _insert(connection, event_type="ipx.something.else.v1")
    publisher = RecordingPublisher()

    relay.relay_once(connection, publisher, tables=(relay.OUTBOX_TABLE,))

    assert publisher.published[0][0] == "ipx.unrouted"


def test_routes_can_be_extended_from_the_environment(monkeypatch):
    monkeypatch.setenv("IPX_OUTBOX_ROUTES", json.dumps({"ipx.custom.v1": "ipx.custom.queue"}))
    assert relay.resolve_queue("ipx.custom.v1") == "ipx.custom.queue"
    assert relay.resolve_queue("ipx.document.uploaded.v1") == "ipx.document.events"


def test_feishu_outbox_rows_are_relayed_to_their_topic(tmp_path, monkeypatch):
    connection = _db(tmp_path, monkeypatch)
    binding = str(uuid.uuid4())
    connection.execute(
        "INSERT INTO feishu_user_bindings(id,tenant_id,app_id,open_id,user_id,agent_id) VALUES(?,?,'cli-app','ou-1',?,?)",
        (binding, TENANT, USER, str(uuid.uuid4())),
    )
    connection.execute(
        "INSERT INTO feishu_inbox_events(event_id,tenant_id,binding_id,source_event_id) VALUES(?,?,?,'source-1')",
        (INBOX, TENANT, binding),
    )
    connection.execute(
        "INSERT INTO feishu_outbox_events(id,tenant_id,inbox_event_id,topic,payload) VALUES(?,?,?,'ipx.agent.run',?)",
        (str(uuid.uuid4()), TENANT, INBOX, json.dumps({"question": "hi"})),
    )
    connection.commit()
    publisher = RecordingPublisher()

    counters = relay.relay_once(connection, publisher, tables=(relay.FEISHU_OUTBOX_TABLE,))

    assert counters["delivered"] == 1
    assert publisher.published[0][0] == "ipx.agent.run"
    assert json.loads(publisher.published[0][1])["data"] == {"question": "hi"}

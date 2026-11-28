"""Transactional outbox delivery.

Writers insert into ``outbox_events`` / ``feishu_outbox_events`` inside their
business transaction. This module is the only code that reads those rows and
publishes them, which is what turns "write-only outbox" into an actual
at-least-once event stream.

Delivery contract
-----------------
* a claim **leases** the row (``next_attempt_at = now + lease``) so several
  relay replicas never publish the same row concurrently;
* the message is published with publisher confirms;
* ``published_at`` is set **after** the broker acknowledged it. A crash in
  between republishes the event; consumers deduplicate with their own
  idempotency key (the ingestion worker uses ``document_id:version``);
* a failing publish increments ``publish_attempts`` and postpones the row with
  exponential backoff until ``IPX_OUTBOX_MAX_ATTEMPTS``, then dead-letters it.

PostgreSQL path
---------------
The relay runs without a tenant, while both outbox tables are protected by
``FORCE ROW LEVEL SECURITY``. Instead of weakening RLS, the claim/ack pair is
implemented as ``SECURITY DEFINER`` functions (Flyway V023, mirroring the
pattern V022 established for the Feishu approval worker).
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

logger = logging.getLogger("ipx.outbox.relay")

OUTBOX_TABLE = "outbox_events"
FEISHU_OUTBOX_TABLE = "feishu_outbox_events"

#: Default event type -> queue mapping. Anything not listed falls back to
#: ``IPX_OUTBOX_DEFAULT_QUEUE`` so an event is never silently dropped.
DEFAULT_ROUTES: dict[str, str] = {
    "ipx.document.uploaded.v1": "ipx.document.events",
    "ipx.document.deleted.v1": "ipx.document.events",
}


@dataclass(frozen=True)
class OutboxRecord:
    """One undelivered outbox row, detached from its table."""

    id: str
    tenant_id: str
    event_type: str
    payload: dict[str, Any]
    occurred_at: str = ""
    attempts: int = 0
    table: str = OUTBOX_TABLE
    topic: str = ""
    aggregate_type: str = ""
    aggregate_id: str = ""
    trace_id: str = field(default_factory=lambda: str(uuid.uuid4()))


class Publisher(Protocol):
    def publish(self, queue: str, body: bytes, message_id: str) -> None: ...


def _now() -> datetime:
    return datetime.now(UTC)


def _now_text() -> str:
    """SQLite stores timestamps as ``YYYY-MM-DD HH:MM:SS``; compare like for like."""
    return _now().strftime("%Y-%m-%d %H:%M:%S")


def _after(seconds: int) -> str:
    return datetime.fromtimestamp(time.time() + seconds, UTC).strftime("%Y-%m-%d %H:%M:%S")


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    text = str(value or "").strip()
    if not text:
        return _now().isoformat()
    return text.replace(" ", "T")


def _as_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {"raw": value}
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    return {}


def routes() -> dict[str, str]:
    """Event type -> queue, extensible through ``IPX_OUTBOX_ROUTES`` (JSON)."""
    merged = dict(DEFAULT_ROUTES)
    raw = os.getenv("IPX_OUTBOX_ROUTES", "").strip()
    if raw:
        try:
            override = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("IPX_OUTBOX_ROUTES is not valid JSON; ignoring it")
            override = {}
        if isinstance(override, dict):
            merged.update({str(key): str(value) for key, value in override.items()})
    return merged


def resolve_queue(event_type: str, topic: str = "") -> str:
    """Queue for an event.

    Feishu outbox rows carry an explicit ``topic``; knowledge events use the
    routing table; everything else goes to the catch-all queue.
    """
    if topic:
        return topic
    mapped = routes().get(event_type)
    if mapped:
        return mapped
    return os.getenv("IPX_OUTBOX_DEFAULT_QUEUE", "ipx.outbox.unrouted").strip() or "ipx.outbox.unrouted"


def build_envelope(record: OutboxRecord) -> dict[str, Any]:
    """The wire format consumers already expect (same shape as ``ingestion_events``)."""
    return {
        "id": record.id,
        "type": record.event_type,
        "occurred_at": _iso(record.occurred_at),
        "tenant_id": record.tenant_id,
        "trace_id": record.trace_id,
        "data": record.payload,
    }


def _row_value(row, key: str, index: int | None = None):
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        if index is not None:
            try:
                return row[index]
            except (KeyError, IndexError, TypeError):
                return None
        return None


def _record_from_row(row, table: str) -> OutboxRecord:
    if table == OUTBOX_TABLE:
        return OutboxRecord(
            id=str(_row_value(row, "event_id", 0)),
            tenant_id=str(_row_value(row, "tenant_id", 1)),
            aggregate_type=str(_row_value(row, "aggregate_type", 2) or ""),
            aggregate_id=str(_row_value(row, "aggregate_id", 3) or ""),
            event_type=str(_row_value(row, "event_type", 4) or ""),
            payload=_as_mapping(_row_value(row, "payload", 5)),
            occurred_at=str(_row_value(row, "occurred_at", 6) or ""),
            attempts=int(_row_value(row, "attempts", 7) or 0),
            table=table,
        )
    return OutboxRecord(
        id=str(_row_value(row, "event_id", 0)),
        tenant_id=str(_row_value(row, "tenant_id", 1)),
        topic=str(_row_value(row, "topic", 2) or ""),
        event_type=str(_row_value(row, "topic", 2) or "ipx.agent.run"),
        payload=_as_mapping(_row_value(row, "payload", 4)),
        occurred_at=str(_row_value(row, "occurred_at", 5) or ""),
        attempts=int(_row_value(row, "attempts", 6) or 0),
        table=table,
    )


def claim_events(conn, table: str, batch_size: int, lease_seconds: int, *, postgres: bool) -> list[OutboxRecord]:
    """Lease up to ``batch_size`` due rows for this relay instance."""
    if postgres:
        function = "ipx_outbox_claim" if table == OUTBOX_TABLE else "ipx_feishu_outbox_claim"
        rows = conn.execute(f"SELECT * FROM {function}(?,?)", (batch_size, lease_seconds)).fetchall()
        return [_record_from_row(row, table) for row in rows]

    now = _now_text()
    if table == OUTBOX_TABLE:
        select_columns = "id,tenant_id,aggregate_type,aggregate_id,event_type,payload,occurred_at AS occurred_at,publish_attempts"
        timestamp_column = "occurred_at"
    else:
        select_columns = "id,tenant_id,topic,inbox_event_id,payload,created_at AS occurred_at,publish_attempts"
        timestamp_column = "created_at"
    rows = conn.execute(
        f"SELECT {select_columns} FROM {table} "
        "WHERE published_at IS NULL AND dead_lettered_at IS NULL "
        "AND (next_attempt_at IS NULL OR next_attempt_at <= ?) "
        f"ORDER BY {timestamp_column} LIMIT ?",
        (now, batch_size),
    ).fetchall()
    records: list[OutboxRecord] = []
    lease_until = _after(lease_seconds)
    for row in rows:
        event_id = str(row["id"])
        updated = conn.execute(
            f"UPDATE {table} SET next_attempt_at=? WHERE id=? AND published_at IS NULL "
            "AND (next_attempt_at IS NULL OR next_attempt_at <= ?)",
            (lease_until, event_id, now),
        ).rowcount
        if not updated:
            continue
        if table == OUTBOX_TABLE:
            records.append(
                OutboxRecord(
                    id=event_id,
                    tenant_id=str(row["tenant_id"]),
                    aggregate_type=str(row["aggregate_type"] or ""),
                    aggregate_id=str(row["aggregate_id"] or ""),
                    event_type=str(row["event_type"] or ""),
                    payload=_as_mapping(row["payload"]),
                    occurred_at=str(row["occurred_at"] or ""),
                    attempts=int(row["publish_attempts"] or 0),
                    table=table,
                )
            )
        else:
            topic = str(row["topic"] or "ipx.agent.run")
            records.append(
                OutboxRecord(
                    id=event_id,
                    tenant_id=str(row["tenant_id"]),
                    topic=topic,
                    event_type=topic,
                    payload=_as_mapping(row["payload"]),
                    occurred_at=str(row["occurred_at"] or ""),
                    attempts=int(row["publish_attempts"] or 0),
                    table=table,
                )
            )
    conn.commit()
    return records


def mark_published(conn, table: str, event_id: str, *, postgres: bool) -> None:
    if postgres:
        function = "ipx_outbox_mark_published" if table == OUTBOX_TABLE else "ipx_feishu_outbox_mark_published"
        conn.execute(f"SELECT {function}(?)", (event_id,))
    else:
        conn.execute(
            f"UPDATE {table} SET published_at=CURRENT_TIMESTAMP,last_error='',next_attempt_at=NULL WHERE id=?",
            (event_id,),
        )
    conn.commit()


def mark_failed(conn, table: str, event_id: str, error: str, retry_after_seconds: int | None, *, postgres: bool) -> None:
    """Record a failed publish; ``None`` retry delay dead-letters the row."""
    if postgres:
        function = "ipx_outbox_mark_failed" if table == OUTBOX_TABLE else "ipx_feishu_outbox_mark_failed"
        conn.execute(f"SELECT {function}(?,?,?)", (event_id, error[:1000], retry_after_seconds))
    else:
        if retry_after_seconds is None:
            conn.execute(
                f"UPDATE {table} SET publish_attempts=publish_attempts+1,last_error=?,"
                "next_attempt_at=NULL,dead_lettered_at=CURRENT_TIMESTAMP WHERE id=?",
                (error[:1000], event_id),
            )
        else:
            conn.execute(
                f"UPDATE {table} SET publish_attempts=publish_attempts+1,last_error=?,next_attempt_at=? WHERE id=?",
                (error[:1000], _after(retry_after_seconds), event_id),
            )
    conn.commit()


def backoff_seconds(attempts: int) -> int:
    """Exponential backoff capped at five minutes."""
    return min(2 ** max(attempts, 1) * 2, 300)


def relay_once(
    conn,
    publisher: Publisher,
    *,
    batch_size: int = 20,
    lease_seconds: int = 60,
    max_attempts: int = 10,
    postgres: bool = False,
    tables: tuple[str, ...] = (OUTBOX_TABLE, FEISHU_OUTBOX_TABLE),
) -> dict[str, int]:
    """Claim, publish and acknowledge one round. Returns counters for logging."""
    delivered = failed = dead_lettered = 0
    for table in tables:
        for record in claim_events(conn, table, batch_size, lease_seconds, postgres=postgres):
            queue = resolve_queue(record.event_type, record.topic)
            body = json.dumps(build_envelope(record), ensure_ascii=False, default=str).encode("utf-8")
            try:
                publisher.publish(queue, body, record.id)
            except Exception as error:  # broker refused or the network dropped
                attempts = record.attempts + 1
                exhausted = attempts >= max_attempts
                mark_failed(
                    conn, table, record.id, str(error),
                    None if exhausted else backoff_seconds(attempts),
                    postgres=postgres,
                )
                failed += 1
                if exhausted:
                    dead_lettered += 1
                    logger.error(
                        "outbox event dead-lettered id=%s type=%s attempts=%d error=%s",
                        record.id, record.event_type, attempts, error,
                    )
                else:
                    logger.warning(
                        "outbox publish failed id=%s type=%s attempts=%d error=%s",
                        record.id, record.event_type, attempts, error,
                    )
                continue
            mark_published(conn, table, record.id, postgres=postgres)
            delivered += 1
            logger.info("outbox event published id=%s type=%s queue=%s", record.id, record.event_type, queue)
    return {"delivered": delivered, "failed": failed, "dead_lettered": dead_lettered}


class RabbitPublisher:
    """Publisher-confirm RabbitMQ client with a lazily reconnecting channel."""

    def __init__(self, url: str) -> None:
        self.url = url
        self._connection = None
        self._channel = None
        self._declared: set[str] = set()

    def _ensure_channel(self):
        if self._channel is not None and getattr(self._connection, "is_open", False):
            return self._channel
        import pika

        self.close()
        self._connection = pika.BlockingConnection(pika.URLParameters(self.url))
        self._channel = self._connection.channel()
        self._channel.confirm_delivery()
        self._declared.clear()
        return self._channel

    def publish(self, queue: str, body: bytes, message_id: str) -> None:
        import pika

        channel = self._ensure_channel()
        if queue not in self._declared:
            channel.queue_declare(queue=queue, durable=True)
            self._declared.add(queue)
        channel.basic_publish(
            exchange="",
            routing_key=queue,
            body=body,
            properties=pika.BasicProperties(
                delivery_mode=2,
                message_id=message_id,
                content_type="application/json",
            ),
            mandatory=True,
        )

    def close(self) -> None:
        try:
            if self._connection is not None and self._connection.is_open:
                self._connection.close()
        except Exception:  # already gone
            pass
        self._connection = None
        self._channel = None
        self._declared.clear()


def enabled() -> bool:
    return os.getenv("IPX_OUTBOX_RELAY_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}


def main() -> None:
    from services.api.database import connect, initialize, is_postgres

    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    initialize()
    interval = float(os.getenv("IPX_OUTBOX_POLL_INTERVAL_SECONDS", "2"))
    batch_size = int(os.getenv("IPX_OUTBOX_BATCH_SIZE", "20"))
    lease_seconds = int(os.getenv("IPX_OUTBOX_LEASE_SECONDS", "60"))
    max_attempts = int(os.getenv("IPX_OUTBOX_MAX_ATTEMPTS", "10"))
    url = os.getenv("RABBITMQ_URL", "amqp://ipx:ipx-local-change-me@rabbitmq:5672/")
    publisher = RabbitPublisher(url)
    logger.info("outbox relay started interval=%.1fs batch=%d", interval, batch_size)
    while True:
        connection = connect()
        try:
            counters = relay_once(
                connection,
                publisher,
                batch_size=batch_size,
                lease_seconds=lease_seconds,
                max_attempts=max_attempts,
                postgres=is_postgres(),
            )
            if any(counters.values()):
                logger.info("outbox relay round %s", counters)
        except Exception:
            logger.exception("outbox relay round failed")
            publisher.close()
            time.sleep(3)
        finally:
            connection.close()
        time.sleep(interval)


if __name__ == "__main__":
    main()

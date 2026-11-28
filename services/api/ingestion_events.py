from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any

from services.observability import trace_headers

_KAFKA_PUBLISHER = None
_KAFKA_BROKERS = ""


def build_uploaded_event(
    tenant_id: str,
    document_id: str,
    knowledge_base_id: str,
    object_key: str,
    sha256: str,
    version: int,
    trace_id: str | None = None,
) -> dict[str, Any]:
    event = {
        "id": str(uuid.uuid4()),
        "type": "ipx.document.uploaded.v1",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "tenant_id": tenant_id,
        "trace_id": trace_id or str(uuid.uuid4()),
        "data": {
            "document_id": document_id,
            "knowledge_base_id": knowledge_base_id,
            "object_key": object_key,
            "sha256": sha256,
            "version": int(version),
        },
    }
    traceparent = trace_headers().get("traceparent")
    if traceparent:
        event["traceparent"] = traceparent
    return event


def _kafka_publisher(brokers: str):
    """复用生产者：每次上传都建连接会显著增加延迟。"""
    global _KAFKA_PUBLISHER, _KAFKA_BROKERS
    if _KAFKA_PUBLISHER is None or _KAFKA_BROKERS != brokers:
        from services.eventbus.kafka import KafkaPublisher

        _KAFKA_PUBLISHER = KafkaPublisher(brokers, client_id="ipx-api")
        _KAFKA_BROKERS = brokers
    return _KAFKA_PUBLISHER


def build_event_publisher():
    """配置了 Kafka 时返回 Kafka publisher，否则返回 ``None``（走 pika）。"""
    brokers = os.getenv("IPX_KAFKA_BROKERS", "").strip()
    return _kafka_publisher(brokers) if brokers else None


def publish_uploaded(event: dict[str, Any], *, url: str | None = None, queue: str | None = None) -> None:
    target_queue = queue or os.getenv("IPX_INGEST_QUEUE", "ipx.document.events")
    publisher = build_event_publisher()
    if publisher is not None:
        publisher.publish(target_queue, json.dumps(event).encode("utf-8"), event["id"])
        return
    import pika

    connection = pika.BlockingConnection(pika.URLParameters(url or os.getenv("RABBITMQ_URL", "amqp://ipx:ipx-local-change-me@rabbitmq:5672/")))
    try:
        channel = connection.channel()
        channel.queue_declare(queue=target_queue, durable=True)
        channel.confirm_delivery()
        channel.basic_publish(
            "",
            target_queue,
            json.dumps(event).encode("utf-8"),
            properties=pika.BasicProperties(
                delivery_mode=2, message_id=event["id"], content_type="application/json",
            ),
        )
    finally:
        connection.close()


def ingestion_mode() -> str:
    """``async`` by default: uploads must not block on PDF parsing and embedding."""
    return (os.getenv("IPX_INGESTION_MODE", "async").strip().lower() or "async")

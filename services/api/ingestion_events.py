from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any


def build_uploaded_event(
    tenant_id: str,
    document_id: str,
    knowledge_base_id: str,
    object_key: str,
    sha256: str,
    version: int,
    trace_id: str | None = None,
) -> dict[str, Any]:
    return {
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


def publish_uploaded(event: dict[str, Any], *, url: str | None = None, queue: str | None = None) -> None:
    import pika

    connection = pika.BlockingConnection(pika.URLParameters(url or os.getenv("RABBITMQ_URL", "amqp://ipx:ipx-local-change-me@rabbitmq:5672/")))
    try:
        channel = connection.channel()
        channel.queue_declare(queue=queue or os.getenv("IPX_INGEST_QUEUE", "ipx.document.events"), durable=True)
        channel.confirm_delivery()
        channel.basic_publish(
            "",
            queue or os.getenv("IPX_INGEST_QUEUE", "ipx.document.events"),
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

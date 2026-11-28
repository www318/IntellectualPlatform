from __future__ import annotations

import json
import logging
import os
import time

from services.api.database import connect, initialize
from services.ingestion_worker.jobs import claim_job, fail_job, finish_job
from services.ingestion_worker.pipeline import index_document

logger = logging.getLogger("ipx.ingestion.worker")
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))

EVENT_QUEUE = os.getenv("IPX_INGEST_QUEUE", "ipx.document.events")
RETRY_QUEUE = os.getenv("IPX_INGEST_RETRY_QUEUE", "ipx.document.retry")
DLQ_QUEUE = os.getenv("IPX_INGEST_DLQ", "ipx.document.dlq")
MAX_RETRIES = int(os.getenv("IPX_INGEST_MAX_RETRIES", "5"))
EVENT_TYPE = "ipx.document.uploaded.v1"


class PermanentIngestionError(RuntimeError):
    pass


def handle_event(event: dict) -> str:
    if event.get("type") != EVENT_TYPE:
        raise PermanentIngestionError(f"unsupported event type {event.get('type')}")
    data = event.get("data") or {}
    tenant_id = str(event.get("tenant_id") or "")
    document_id = str(data.get("document_id") or "")
    version = int(data.get("version") or 0)
    if not tenant_id or not document_id or version < 1:
        raise PermanentIngestionError("document.uploaded event is missing tenant/document/version")
    idempotency_key = f"{document_id}:{version}"
    state = claim_job(tenant_id, document_id, version, idempotency_key)
    if state != "claimed":
        logger.info("skip ingestion document=%s state=%s", document_id, state)
        return state
    db = connect(tenant_id)
    try:
        index_document(db, tenant_id, document_id, version)
        finish_job(tenant_id, idempotency_key)
        return "indexed"
    except Exception as error:
        fail_job(tenant_id, idempotency_key, str(error))
        raise
    finally:
        db.close()


def _retry_message(channel, method, properties, body, retries: int, error: str) -> None:
    import pika

    message_id = properties.message_id or "unknown"
    headers = dict(properties.headers or {})
    if retries >= MAX_RETRIES:
        channel.basic_publish(
            "", DLQ_QUEUE, body,
            pika.BasicProperties(delivery_mode=2, message_id=message_id, headers={**headers, "x-ipx-failure": error[:200]}, content_type="application/json"),
        )
        logger.error("ingestion event moved to DLQ message_id=%s error=%s", message_id, error)
    else:
        channel.basic_publish(
            "", RETRY_QUEUE, body,
            pika.BasicProperties(delivery_mode=2, message_id=message_id, headers={**headers, "x-ipx-retries": retries + 1}, content_type="application/json", expiration="5000"),
        )
    channel.basic_ack(method.delivery_tag)


def _event_callback(channel, method, properties, body):
    retries = int((properties.headers or {}).get("x-ipx-retries", 0))
    try:
        event = json.loads(body)
    except Exception as error:
        _retry_message(channel, method, properties, body, MAX_RETRIES, f"invalid event JSON: {error}")
        return
    try:
        handle_event(event)
        channel.basic_ack(method.delivery_tag)
    except PermanentIngestionError as error:
        _retry_message(channel, method, properties, body, MAX_RETRIES, str(error))
    except Exception as error:
        logger.exception("ingestion failed retry=%d", retries)
        _retry_message(channel, method, properties, body, retries, str(error))


def main() -> None:
    import pika

    initialize()
    url = os.getenv("RABBITMQ_URL", "amqp://ipx:ipx-local-change-me@rabbitmq:5672/")
    while True:
        try:
            connection = pika.BlockingConnection(pika.URLParameters(url))
            channel = connection.channel()
            channel.queue_declare(queue=EVENT_QUEUE, durable=True)
            channel.queue_declare(queue=DLQ_QUEUE, durable=True)
            channel.queue_declare(
                queue=RETRY_QUEUE, durable=True,
                arguments={"x-message-ttl": 5000, "x-dead-letter-exchange": "", "x-dead-letter-routing-key": EVENT_QUEUE},
            )
            channel.basic_qos(prefetch_count=1)
            logger.info("ingestion worker consuming queue=%s", EVENT_QUEUE)
            for method, properties, body in channel.consume(EVENT_QUEUE, auto_ack=False, inactivity_timeout=5):
                if method is not None:
                    _event_callback(channel, method, properties, body)
        except Exception:
            logger.exception("ingestion worker connection failed; retrying")
            time.sleep(3)


if __name__ == "__main__":
    main()

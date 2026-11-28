from __future__ import annotations

import json
import logging
import os
import time

from services.api.database import connect, initialize
from services.ingestion_worker.jobs import claim_job, fail_job, finish_job
from services.ingestion_worker.pipeline import index_document
from services.observability import extract_context, span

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
        with span("ipx.ingestion.event", {
            "ipx.event_type": event.get("type", ""),
            "ipx.document_id": (event.get("data") or {}).get("document_id", ""),
        }, parent=extract_context(event.get("traceparent", ""))):
            handle_event(event)
        channel.basic_ack(method.delivery_tag)
    except PermanentIngestionError as error:
        _retry_message(channel, method, properties, body, MAX_RETRIES, str(error))
    except Exception as error:
        logger.exception("ingestion failed retry=%d", retries)
        _retry_message(channel, method, properties, body, retries, str(error))


def _run_kafka() -> None:
    """Kafka 消费循环。

    幂等仍由 ``claim_job(document_id:version)`` 保证；位点在处理完成后手动提交，
    因此崩溃会重放最后一条事件，而不会跳过它。延迟用 sleep 近似，Kafka 本身
    没有 RabbitMQ 的 TTL + 死信交换机组合。
    """
    from services.eventbus.kafka import KafkaConsumer, KafkaPublisher

    brokers = os.getenv("IPX_KAFKA_BROKERS", "").strip()
    topic = os.getenv("IPX_INGEST_TOPIC", EVENT_QUEUE)
    retry_topic = os.getenv("IPX_INGEST_RETRY_TOPIC", RETRY_QUEUE)
    dlq_topic = os.getenv("IPX_INGEST_DLQ_TOPIC", DLQ_QUEUE)
    group_id = os.getenv("IPX_INGEST_GROUP", "ipx-ingestion")
    consumer = KafkaConsumer(brokers, [topic, retry_topic], group_id)
    publisher = KafkaPublisher(brokers, client_id="ipx-ingestion-worker")
    logger.info("ingestion worker consuming Kafka topics=%s,%s group=%s", topic, retry_topic, group_id)
    try:
        while True:
            try:
                for message in consumer.poll(timeout_ms=5000):
                    _handle_kafka_message(message, publisher, retry_topic, dlq_topic)
                    consumer.commit()
            except Exception:
                logger.exception("ingestion worker Kafka poll failed; retrying")
                time.sleep(3)
    finally:
        consumer.close()
        publisher.close()


def _handle_kafka_message(message, publisher, retry_topic: str, dlq_topic: str) -> None:
    try:
        event = json.loads(message.value)
    except Exception as error:
        _kafka_requeue(publisher, message, MAX_RETRIES, f"invalid event JSON: {error}", retry_topic, dlq_topic)
        return
    try:
        with span("ipx.ingestion.event", {
            "ipx.event_type": event.get("type", ""),
            "ipx.document_id": (event.get("data") or {}).get("document_id", ""),
        }, parent=extract_context(event.get("traceparent", ""))):
            handle_event(event)
    except PermanentIngestionError as error:
        _kafka_requeue(publisher, message, MAX_RETRIES, str(error), retry_topic, dlq_topic)
    except Exception as error:
        logger.exception("ingestion failed retry=%d", message.attempt)
        _kafka_requeue(publisher, message, message.attempt, str(error), retry_topic, dlq_topic)


def _kafka_requeue(publisher, message, retries: int, error: str, retry_topic: str, dlq_topic: str) -> None:
    if retries >= MAX_RETRIES:
        publisher.publish(dlq_topic, message.value, message.key or "unknown", headers={"x-ipx-failure": error[:200]})
        logger.error("ingestion event moved to Kafka DLQ key=%s error=%s", message.key, error)
        return
    # 指数退避，避免失败事件在重试主题上形成热循环。
    time.sleep(min(2 ** (retries + 1), 30))
    publisher.publish(
        retry_topic, message.value, message.key or "unknown",
        headers={"x-ipx-retries": str(retries + 1)},
    )


def main() -> None:
    from services.observability import setup_tracing

    setup_tracing()
    initialize()
    if os.getenv("IPX_KAFKA_BROKERS", "").strip():
        _run_kafka()
        return
    import pika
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

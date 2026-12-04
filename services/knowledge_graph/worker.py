"""KG-05 图谱构建 worker。

消费 ``ipx.knowledge_graph.jobs``（RabbitMQ，或配置 Kafka 时消费同名主题）。
与 ``ingestion_worker.worker`` 保持相同的可靠性契约：手动 ack、重试队列、
指数退避与死信队列；幂等由 ``kg_build_jobs`` 的
``(tenant_id, idempotency_key)`` 保证。
"""
from __future__ import annotations

import json
import logging
import os
import time

from services.api import graph_acl
from services.api.database import connect, initialize
from services.knowledge_graph import builder
from services.observability import extract_context, setup_tracing, span

logger = logging.getLogger("ipx.knowledge_graph.worker")
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))

EVENT_QUEUE = os.getenv("IPX_KG_BUILD_QUEUE", builder.BUILD_QUEUE)
RETRY_QUEUE = os.getenv("IPX_KG_BUILD_RETRY_QUEUE", "ipx.knowledge_graph.retry")
DLQ_QUEUE = os.getenv("IPX_KG_BUILD_DLQ", "ipx.knowledge_graph.dlq")
MAX_RETRIES = int(os.getenv("IPX_KG_BUILD_MAX_RETRIES", "5"))
EVENT_TYPE = builder.BUILD_EVENT_TYPE


class PermanentBuildError(RuntimeError):
    """重试不可能成功的错误（文档已删除、版本不匹配、事件结构错误）。"""


def handle_event(event: dict) -> str:
    event_type = event.get("type")
    if event_type == builder.BUILD_EVENT_TYPE:
        return _handle_build(event)
    if event_type == graph_acl.ACL_RECALC_EVENT_TYPE:
        return _handle_acl_recalculation(event)
    raise PermanentBuildError(f"unsupported event type {event_type}")


def _handle_acl_recalculation(event: dict) -> str:
    data = event.get("data") or {}
    tenant_id = str(event.get("tenant_id") or data.get("tenant_id") or "")
    if not tenant_id:
        raise PermanentBuildError("acl recalculation is missing tenant_id")
    db = connect(tenant_id)
    try:
        graph_acl.recalculate_visibility(
            db, tenant_id,
            actor_id=str(data.get("actor_id") or "") or None,
            reason=str(data.get("reason") or ""),
        )
        return "recalculated"
    finally:
        db.close()


def _handle_build(event: dict) -> str:
    data = event.get("data") or {}
    tenant_id = str(event.get("tenant_id") or data.get("tenant_id") or "")
    document_id = str(data.get("document_id") or "")
    raw_version = data.get("version")
    version = int(raw_version) if raw_version not in (None, "") else None
    if not tenant_id or not document_id:
        raise PermanentBuildError("build request is missing tenant/document")
    idempotency_key = builder.build_idempotency_key(document_id, version)
    state = builder.claim_build_job(
        tenant_id, document_id, version, idempotency_key=idempotency_key,
    )
    if state == "missing":
        raise PermanentBuildError(f"document {document_id} no longer exists")
    if state != "claimed":
        logger.info("skip graph build document=%s state=%s", document_id, state)
        return state
    db = connect(tenant_id)
    try:
        result = builder.build_document_graph(db, tenant_id, document_id, version)
        builder.finish_build_job(
            tenant_id, idempotency_key,
            processed_count=result["entities"] + result["facts"],
        )
        return "built"
    except (LookupError, ValueError) as error:
        builder.fail_build_job(tenant_id, idempotency_key, str(error))
        raise PermanentBuildError(str(error)) from error
    except Exception as error:
        builder.fail_build_job(tenant_id, idempotency_key, str(error))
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
            pika.BasicProperties(
                delivery_mode=2, message_id=message_id,
                headers={**headers, "x-ipx-failure": error[:200]},
                content_type="application/json",
            ),
        )
        logger.error("graph build event moved to DLQ message_id=%s error=%s", message_id, error)
    else:
        channel.basic_publish(
            "", RETRY_QUEUE, body,
            pika.BasicProperties(
                delivery_mode=2, message_id=message_id,
                headers={**headers, "x-ipx-retries": retries + 1},
                content_type="application/json", expiration="5000",
            ),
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
        with span("ipx.knowledge_graph.build", {
            "ipx.event_type": event.get("type", ""),
            "ipx.document_id": (event.get("data") or {}).get("document_id", ""),
        }, parent=extract_context(event.get("traceparent", ""))):
            handle_event(event)
        channel.basic_ack(method.delivery_tag)
    except PermanentBuildError as error:
        _retry_message(channel, method, properties, body, MAX_RETRIES, str(error))
    except Exception as error:
        logger.exception("graph build failed retry=%d", retries)
        _retry_message(channel, method, properties, body, retries, str(error))


def _run_kafka() -> None:
    from services.eventbus.kafka import KafkaConsumer, KafkaPublisher

    brokers = os.getenv("IPX_KAFKA_BROKERS", "").strip()
    topic = os.getenv("IPX_KG_BUILD_TOPIC", EVENT_QUEUE)
    retry_topic = os.getenv("IPX_KG_BUILD_RETRY_TOPIC", RETRY_QUEUE)
    dlq_topic = os.getenv("IPX_KG_BUILD_DLQ_TOPIC", DLQ_QUEUE)
    group_id = os.getenv("IPX_KG_BUILD_GROUP", "ipx-knowledge-graph")
    consumer = KafkaConsumer(brokers, [topic, retry_topic], group_id)
    publisher = KafkaPublisher(brokers, client_id="ipx-knowledge-graph-worker")
    logger.info("graph build worker consuming Kafka topics=%s,%s group=%s", topic, retry_topic, group_id)
    try:
        while True:
            try:
                for message in consumer.poll(timeout_ms=5000):
                    _handle_kafka_message(message, publisher, retry_topic, dlq_topic)
                    consumer.commit()
            except Exception:
                logger.exception("graph build worker Kafka poll failed; retrying")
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
        with span("ipx.knowledge_graph.build", {
            "ipx.event_type": event.get("type", ""),
            "ipx.document_id": (event.get("data") or {}).get("document_id", ""),
        }, parent=extract_context(event.get("traceparent", ""))):
            handle_event(event)
    except PermanentBuildError as error:
        _kafka_requeue(publisher, message, MAX_RETRIES, str(error), retry_topic, dlq_topic)
    except Exception as error:
        logger.exception("graph build failed retry=%d", message.attempt)
        _kafka_requeue(publisher, message, message.attempt, str(error), retry_topic, dlq_topic)


def _kafka_requeue(publisher, message, retries: int, error: str, retry_topic: str, dlq_topic: str) -> None:
    if retries >= MAX_RETRIES:
        publisher.publish(dlq_topic, message.value, message.key or "unknown", headers={"x-ipx-failure": error[:200]})
        logger.error("graph build event moved to Kafka DLQ key=%s error=%s", message.key, error)
        return
    time.sleep(min(2 ** (retries + 1), 30))
    publisher.publish(
        retry_topic, message.value, message.key or "unknown",
        headers={"x-ipx-retries": str(retries + 1)},
    )


def main() -> None:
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
            logger.info("graph build worker consuming queue=%s", EVENT_QUEUE)
            for method, properties, body in channel.consume(EVENT_QUEUE, auto_ack=False, inactivity_timeout=5):
                if method is not None:
                    _event_callback(channel, method, properties, body)
        except Exception:
            logger.exception("graph build worker connection failed; retrying")
            time.sleep(3)


if __name__ == "__main__":
    main()

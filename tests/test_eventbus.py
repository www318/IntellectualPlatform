"""事件总线适配层：主题命名、Webhook 投递与传输选择。

Kafka 真连用例只在 ``IPX_KAFKA_BROKERS`` 存在时运行；其余用例不依赖 broker，
因此本地与 CI 都能稳定通过。
"""
from __future__ import annotations

import json
import os

import httpx
import pytest

from services.api import ingestion_events
from services.eventbus import InMemoryBus, WebhookPublisher, topic_for
from services.eventbus.composite import CompositePublisher
from services.eventbus.kafka import KafkaPublisher
from services.outbox_relay import relay


def test_topic_names_are_namespaced_once():
    assert topic_for("ipx.document.events") == "ipx.document.events"
    assert topic_for("document.events") == "ipx.document.events"
    assert topic_for("") == "ipx.outbox.unrouted"


def test_in_memory_bus_records_messages():
    bus = InMemoryBus()
    bus.publish("ipx.document.events", b"{}", "m-1")
    bus.publish("ipx.other", b"{}", "m-2")
    assert [item[2] for item in bus.published_for("ipx.document.events")] == ["m-1"]
    assert len(bus.drain()) == 2
    assert bus.messages == []


def _webhook_client(seen: list[httpx.Request], status_code: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status_code, json={"ok": status_code == 200})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_webhook_publisher_posts_envelope_with_routing_headers():
    seen: list[httpx.Request] = []
    publisher = WebhookPublisher("https://n8n.example.test/webhook/ipx", client=_webhook_client(seen))
    body = json.dumps({"id": "e1", "type": "ipx.document.uploaded.v1", "data": {}}).encode()

    publisher.publish("ipx.document.events", body, "e1")

    assert len(seen) == 1
    request = seen[0]
    assert str(request.url) == "https://n8n.example.test/webhook/ipx"
    assert request.headers["X-IPX-Event-Type"] == "ipx.document.uploaded.v1"
    assert request.headers["X-IPX-Message-Id"] == "e1"
    assert json.loads(request.content)["type"] == "ipx.document.uploaded.v1"


def test_webhook_publisher_fails_on_non_2xx():
    seen: list[httpx.Request] = []
    publisher = WebhookPublisher("https://n8n.example.test/webhook/ipx", client=_webhook_client(seen, 500))
    with pytest.raises(RuntimeError, match="HTTP 500"):
        publisher.publish("ipx.document.events", b"{}", "e1")


def test_outbox_relay_selects_transport_from_environment(monkeypatch):
    monkeypatch.setenv("IPX_OUTBOX_TRANSPORT", "kafka")
    monkeypatch.setenv("IPX_KAFKA_BROKERS", "localhost:9092")
    assert isinstance(relay.build_publisher(), KafkaPublisher)

    monkeypatch.setenv("IPX_OUTBOX_TRANSPORT", "webhook")
    monkeypatch.setenv("IPX_N8N_WEBHOOK_URL", "https://n8n.example.test/webhook")
    assert isinstance(relay.build_publisher(), WebhookPublisher)

    monkeypatch.setenv("IPX_OUTBOX_TRANSPORT", "rabbit")
    assert isinstance(relay.build_publisher(), relay.RabbitPublisher)


def test_missing_configuration_is_reported_not_silently_degraded(monkeypatch):
    monkeypatch.setenv("IPX_OUTBOX_TRANSPORT", "kafka")
    monkeypatch.delenv("IPX_KAFKA_BROKERS", raising=False)
    with pytest.raises(RuntimeError, match="IPX_KAFKA_BROKERS"):
        relay.build_publisher()


def test_composite_publisher_routes_documents_to_kafka_and_feishu_to_rabbit():
    class Recording:
        def __init__(self):
            self.queues: list[str] = []

        def publish(self, queue, body, message_id):
            self.queues.append(queue)

        def close(self):
            pass

    rabbit, kafka = Recording(), Recording()
    publisher = CompositePublisher(rabbit, kafka)
    publisher.publish("ipx.document.events", b"{}", "1")
    publisher.publish("ipx.connector.document.changed.v1", b"{}", "2")
    publisher.publish("ipx.agent.run", b"{}", "3")
    publisher.publish("ipx.feishu.events", b"{}", "4")
    assert kafka.queues == ["ipx.document.events", "ipx.connector.document.changed.v1"]
    assert rabbit.queues == ["ipx.agent.run", "ipx.feishu.events"]


def test_split_transport_requires_kafka_brokers(monkeypatch):
    monkeypatch.setenv("IPX_OUTBOX_TRANSPORT", "split")
    monkeypatch.setenv("IPX_KAFKA_BROKERS", "localhost:9092")
    assert isinstance(relay.build_publisher(), CompositePublisher)
    monkeypatch.delenv("IPX_KAFKA_BROKERS")
    with pytest.raises(RuntimeError, match="IPX_KAFKA_BROKERS"):
        relay.build_publisher()


def test_envelope_carries_traceparent_only_when_tracing_is_active(monkeypatch):
    record = relay.OutboxRecord(
        id="e1", tenant_id="t1", event_type="ipx.document.uploaded.v1",
        payload={"document_id": "d1", "version": 1},
    )
    monkeypatch.setattr(relay, "trace_headers", lambda: {})
    assert "traceparent" not in relay.build_envelope(record)
    monkeypatch.setattr(relay, "trace_headers", lambda: {"traceparent": "00-abc-def-01"})
    assert relay.build_envelope(record)["traceparent"] == "00-abc-def-01"


def test_upload_event_publisher_uses_kafka_when_configured(monkeypatch):
    monkeypatch.delenv("IPX_KAFKA_BROKERS", raising=False)
    assert ingestion_events.build_event_publisher() is None

    monkeypatch.setenv("IPX_KAFKA_BROKERS", "localhost:9092")
    publisher = ingestion_events.build_event_publisher()
    assert isinstance(publisher, KafkaPublisher)
    assert publisher.brokers == "localhost:9092"
    # 同一配置复用同一个生产者，避免每次上传都建连接。
    assert ingestion_events.build_event_publisher() is publisher
    ingestion_events._KAFKA_PUBLISHER = None
    ingestion_events._KAFKA_BROKERS = ""


class _HeaderRecordingPublisher:
    def __init__(self) -> None:
        self.published: list[tuple[str, bytes, str, dict[str, str]]] = []

    def publish(self, queue: str, body: bytes, message_id: str, headers: dict[str, str] | None = None) -> None:
        self.published.append((queue, body, message_id, dict(headers or {})))


def test_kafka_requeue_retries_then_dead_letters(monkeypatch):
    from services.ingestion_worker import worker

    monkeypatch.setattr(worker, "time", type("T", (), {"sleep": staticmethod(lambda _: None)}))
    publisher = _HeaderRecordingPublisher()

    class Message:
        topic = "ipx.document.events"
        key = "e1"
        value = b"{}"
        attempt = 0

    message = Message()
    worker._kafka_requeue(publisher, message, 0, "boom", "ipx.document.retry", "ipx.document.dlq")
    assert publisher.published[-1][0] == "ipx.document.retry"
    assert publisher.published[-1][3] == {"x-ipx-retries": "1"}

    worker._kafka_requeue(publisher, message, worker.MAX_RETRIES, "boom", "ipx.document.retry", "ipx.document.dlq")
    assert publisher.published[-1][0] == "ipx.document.dlq"
    assert publisher.published[-1][3]["x-ipx-failure"] == "boom"


@pytest.mark.skipif(not os.getenv("IPX_KAFKA_BROKERS"), reason="需要真实 Kafka broker")
def test_kafka_publish_consume_roundtrip():
    from services.eventbus.kafka import KafkaConsumer

    brokers = os.environ["IPX_KAFKA_BROKERS"]
    topic = "ipx.test.eventbus"
    publisher = KafkaPublisher(brokers, client_id="ipx-test-producer")
    consumer = KafkaConsumer(brokers, [topic], "ipx-test-group", client_id="ipx-test-consumer")
    try:
        publisher.publish(topic, b'{"ok": true}', "roundtrip-1")
        messages = []
        for _ in range(10):
            messages = consumer.poll(timeout_ms=1000)
            if messages:
                break
        assert messages and messages[0].value == b'{"ok": true}'
        consumer.commit()
    finally:
        consumer.close()
        publisher.close()

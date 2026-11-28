"""Kafka 事件总线适配。

选用 kafka-python：纯 Python、无编译依赖，且按需导入——没有启用 Kafka 的部署
不需要安装该包，导入本模块也不会失败。

主题命名规则：队列名已以 ``ipx.`` 开头时原样作为主题名，否则补前缀。这样
outbox 路由表（``ipx.document.events``）无需为 Kafka 单独维护一份。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger("ipx.eventbus.kafka")

TOPIC_PREFIX = "ipx."


def topic_for(queue: str) -> str:
    """队列名 → Kafka 主题名。"""
    name = (queue or "").strip()
    if not name:
        return "ipx.outbox.unrouted"
    return name if name.startswith(TOPIC_PREFIX) else f"{TOPIC_PREFIX}{name}"


def _load_kafka():
    try:
        import kafka  # type: ignore
    except ImportError as error:  # pragma: no cover - 仅在未安装依赖时触发
        raise RuntimeError(
            "Kafka 已启用但未安装 kafka-python，请执行 pip install 'kafka-python>=2.0,<3'"
        ) from error
    return kafka


@dataclass(frozen=True)
class KafkaMessage:
    """一条已拉取、尚未提交位点的消息。"""

    topic: str
    key: str
    value: bytes
    attempt: int = 0


def _header_attempt(headers) -> int:
    for key, value in headers or []:
        if key == "x-ipx-retries":
            try:
                return int(value)
            except (TypeError, ValueError):
                return 0
    return 0


class KafkaPublisher:
    """带 ack=all 的同步 publisher；连接惰性建立，失败时由上层重试。"""

    def __init__(self, brokers: str, *, client_id: str = "ipx-eventbus") -> None:
        if not brokers.strip():
            raise ValueError("Kafka brokers are required")
        self.brokers = brokers.strip()
        self.client_id = client_id
        self._producer = None

    def _ensure_producer(self):
        if self._producer is not None:
            return self._producer
        kafka = _load_kafka()
        self._producer = kafka.KafkaProducer(
            bootstrap_servers=self.brokers,
            client_id=self.client_id,
            acks="all",
            retries=3,
            linger_ms=5,
        )
        return self._producer

    def publish(
        self,
        queue: str,
        body: bytes,
        message_id: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        producer = self._ensure_producer()
        message_headers = [("content-type", b"application/json")]
        message_headers.extend((key, str(value).encode("utf-8")) for key, value in (headers or {}).items())
        future = producer.send(
            topic_for(queue),
            key=message_id.encode("utf-8"),
            value=body,
            headers=message_headers,
        )
        future.get(timeout=10)

    def close(self) -> None:
        if self._producer is not None:
            try:
                self._producer.close(timeout=5)
            except Exception:  # 已断开
                pass
        self._producer = None


class KafkaConsumer:
    """手动提交位点的消费者；消费组保证同一分区内不被重复处理。"""

    def __init__(
        self,
        brokers: str,
        topics: list[str],
        group_id: str,
        *,
        client_id: str = "ipx-ingestion",
        max_records: int = 10,
    ) -> None:
        if not brokers.strip():
            raise ValueError("Kafka brokers are required")
        self.brokers = brokers.strip()
        self.topics = [topic_for(topic) for topic in topics]
        self.group_id = group_id
        self.client_id = client_id
        self.max_records = max_records
        self._consumer = None

    def _ensure_consumer(self):
        if self._consumer is not None:
            return self._consumer
        kafka = _load_kafka()
        self._consumer = kafka.KafkaConsumer(
            *self.topics,
            bootstrap_servers=self.brokers,
            group_id=self.group_id,
            client_id=self.client_id,
            enable_auto_commit=False,
            auto_offset_reset="earliest",
            max_poll_records=self.max_records,
        )
        return self._consumer

    def poll(self, timeout_ms: int = 5000) -> list[KafkaMessage]:
        consumer = self._ensure_consumer()
        batches = consumer.poll(timeout_ms=timeout_ms, max_records=self.max_records)
        messages: list[KafkaMessage] = []
        for records in batches.values():
            for record in records:
                messages.append(
                    KafkaMessage(
                        topic=record.topic,
                        key=(record.key or b"").decode("utf-8", "replace"),
                        value=record.value or b"",
                        attempt=_header_attempt(record.headers),
                    )
                )
        return messages

    def commit(self) -> None:
        self._ensure_consumer().commit()

    def close(self) -> None:
        if self._consumer is not None:
            try:
                self._consumer.close()
            except Exception:  # 已断开
                pass
        self._consumer = None

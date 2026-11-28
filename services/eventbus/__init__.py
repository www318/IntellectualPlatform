"""事件总线适配层。

文档处理流水线可通过 Kafka 承载 ``document.uploaded`` 事件，飞书链路继续使用
RabbitMQ。所有实现都遵循 ``publish(queue, body, message_id)`` 这一最小契约，
outbox relay 因此不需要知道底层是哪种 broker。
"""
from __future__ import annotations

from services.eventbus.composite import CompositePublisher
from services.eventbus.kafka import KafkaConsumer, KafkaMessage, KafkaPublisher, topic_for
from services.eventbus.memory import InMemoryBus
from services.eventbus.webhook import WebhookPublisher

__all__ = [
    "CompositePublisher",
    "InMemoryBus",
    "KafkaConsumer",
    "KafkaMessage",
    "KafkaPublisher",
    "WebhookPublisher",
    "topic_for",
]

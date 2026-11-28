"""按事件类型拆分 broker。

默认部署仍只有 RabbitMQ。需要把文档/连接器事件放到 Kafka、飞书与审批留在
Rabbit 时，设置 ``IPX_OUTBOX_TRANSPORT=split``：本类按队列前缀路由，
两个 publisher 都保持原有 confirm 语义。
"""
from __future__ import annotations

DOCUMENT_PREFIXES = ("ipx.document.", "ipx.connector.")


class CompositePublisher:
    def __init__(self, rabbit, kafka) -> None:
        self.rabbit = rabbit
        self.kafka = kafka

    def _target(self, queue: str):
        return self.kafka if queue.startswith(DOCUMENT_PREFIXES) else self.rabbit

    def publish(self, queue: str, body: bytes, message_id: str) -> None:
        self._target(queue).publish(queue, body, message_id)

    def close(self) -> None:
        for publisher in (self.rabbit, self.kafka):
            try:
                publisher.close()
            except Exception:  # 已断开
                pass

"""Connector Hub 变更事件。

同步成功后把变更发布到 ``ipx.connector.document.changed.v1``，供下游索引、
审计或外部自动化消费。未配置 Kafka 时是 no-op；发布失败只记录日志，不回滚
已经完成的同步（事件是二级一致性，不能拖垮主链路）。
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import UTC, datetime

from services.observability import trace_headers

logger = logging.getLogger("ipx.connector_hub.events")

TOPIC = "ipx.connector.document.changed.v1"
_PUBLISHER = None


class ConnectorEventPublisher:
    def __init__(self, publisher=None) -> None:
        if publisher is not None:
            self._publisher = publisher
            return
        brokers = os.getenv("IPX_KAFKA_BROKERS", "").strip()
        if not brokers:
            self._publisher = None
            return
        from services.eventbus.kafka import KafkaPublisher

        self._publisher = KafkaPublisher(brokers, client_id="ipx-connector-hub")

    @property
    def enabled(self) -> bool:
        return self._publisher is not None

    def publish(
        self,
        *,
        tenant_id: str,
        data_source_id: str,
        change_type: str,
        external_id: str,
        document_id: str,
        checksum: str,
    ) -> None:
        if self._publisher is None:
            return
        event = {
            "id": str(uuid.uuid4()),
            "type": TOPIC,
            "occurred_at": datetime.now(UTC).isoformat(),
            "tenant_id": tenant_id,
            "trace_id": str(uuid.uuid4()),
            "data": {
                "data_source_id": data_source_id,
                "external_id": external_id,
                "change_type": change_type,
                "document_id": document_id,
                "checksum": checksum,
            },
        }
        traceparent = trace_headers().get("traceparent")
        if traceparent:
            event["traceparent"] = traceparent
        try:
            self._publisher.publish(TOPIC, json.dumps(event, ensure_ascii=False).encode("utf-8"), event["id"])
        except Exception as error:
            logger.warning("connector change event publish failed: %s", error)


def get_event_publisher() -> ConnectorEventPublisher:
    global _PUBLISHER
    if _PUBLISHER is None:
        _PUBLISHER = ConnectorEventPublisher()
    return _PUBLISHER


def reset_event_publisher() -> None:
    global _PUBLISHER
    _PUBLISHER = None

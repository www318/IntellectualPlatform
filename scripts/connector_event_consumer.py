#!/usr/bin/env python3
"""Connector Hub 变更事件消费者示例。

只做解析、日志与位点提交，不修改业务数据；下游可以在这里接入自己的索引、
审计或通知。真实部署建议独立进程运行：

    python3 scripts/connector_event_consumer.py --group my-consumer --limit 100
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.eventbus.kafka import KafkaConsumer  # noqa: E402

TOPIC = "ipx.connector.document.changed.v1"
REQUIRED = {"data_source_id", "external_id", "change_type", "document_id", "checksum"}
logger = logging.getLogger("ipx.connector_hub.consumer")


def parse_event(body: bytes) -> dict:
    try:
        event = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise ValueError(f"invalid event JSON: {error}") from error
    if event.get("type") != TOPIC:
        raise ValueError(f"unsupported event type: {event.get('type')}")
    data = event.get("data")
    if not isinstance(data, dict) or not REQUIRED <= set(data):
        raise ValueError("connector event is missing required data fields")
    return event


def consume(
    brokers: str,
    group_id: str,
    *,
    topic: str = TOPIC,
    limit: int = 0,
    consumer=None,
) -> int:
    consumer = consumer or KafkaConsumer(brokers, [topic], group_id)
    processed = 0
    try:
        while not limit or processed < limit:
            messages = consumer.poll(timeout_ms=5000)
            if not messages:
                break
            for message in messages:
                try:
                    event = parse_event(message.value)
                except ValueError as error:
                    logger.error("dropping invalid connector event: %s", error)
                    consumer.commit()
                    continue
                data = event["data"]
                logger.info(
                    "connector change type=%s tenant=%s source=%s external_id=%s document=%s",
                    data["change_type"], event.get("tenant_id"), data["data_source_id"],
                    data["external_id"], data["document_id"],
                )
                processed += 1
                consumer.commit()
                if limit and processed >= limit:
                    break
    finally:
        consumer.close()
    return processed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="消费 IPX Connector Hub 变更事件")
    parser.add_argument("--brokers", default=os.getenv("IPX_KAFKA_BROKERS", ""))
    parser.add_argument("--group", default="ipx-connector-consumer")
    parser.add_argument("--topic", default=TOPIC)
    parser.add_argument("--limit", type=int, default=0, help="处理 N 条后退出；0 表示持续消费")
    args = parser.parse_args(argv)
    if not args.brokers:
        parser.error("--brokers or IPX_KAFKA_BROKERS is required")
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    count = consume(args.brokers, args.group, topic=args.topic, limit=args.limit)
    print(f"processed {count} events")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

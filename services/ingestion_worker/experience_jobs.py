"""经验事件的可靠消费端（E2E-06-01a）。

消费 outbox relay 投递的 ``ipx.experience.event.v1`` 事件，把结构化证据落到
``experience_events``。这一层只做「存档」，不做归纳、不打分、不检索。

幂等：``(tenant_id, dedupe_key)`` 唯一键；同一事件重复投递返回 0，不产生副本。
重试：落库异常时把消息带 ``x-attempts`` 重新入队（上限
``IPX_EXPERIENCE_MAX_ATTEMPTS``），超过上限才放弃并记 ERROR；成功与放弃都 ack，
所以毒消息不会阻塞队列。解析失败（非 JSON、没有 data）直接丢弃。

运行：``python3 -m services.ingestion_worker.experience_jobs``（队列
``IPX_EXPERIENCE_QUEUE``，默认 ``ipx.experience.events``）。
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Any

logger = logging.getLogger("ipx.experience.worker")

QUEUE = os.getenv("IPX_EXPERIENCE_QUEUE", "ipx.experience.events")
EVENT_TYPE = "ipx.experience.event.v1"
MAX_ATTEMPTS = int(os.getenv("IPX_EXPERIENCE_MAX_ATTEMPTS", "5"))


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def store_event(db, data: dict) -> bool:
    """写入一条证据；重复 dedupe_key 返回 False。"""
    tenant_id = _text(data.get("tenant_id"))
    source_type = _text(data.get("source_type"))
    source_id = _text(data.get("source_id"))
    event = _text(data.get("event"))
    dedupe_key = _text(data.get("dedupe_key"))
    if not (tenant_id and source_type and source_id and event and dedupe_key):
        raise ValueError("experience event is missing tenant/source/event/dedupe_key")
    try:
        uuid.UUID(source_id)
    except ValueError as error:
        raise ValueError("experience event source_id must be a uuid") from error
    cursor = db.execute(
        "INSERT INTO experience_events("
        "id,tenant_id,source_type,source_id,event,dedupe_key,project_id,session_id,"
        "worktree_id,actor_user_id,payload,occurred_at"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,COALESCE(?::timestamptz, now())) "
        "ON CONFLICT (tenant_id,dedupe_key) DO NOTHING",
        (
            str(uuid.uuid4()),
            tenant_id,
            source_type,
            source_id,
            event,
            dedupe_key,
            _text(data.get("project_id")) or None,
            _text(data.get("session_id")) or None,
            _text(data.get("worktree_id")) or None,
            _text(data.get("actor_user_id")) or None,
            data,
            _text(data.get("occurred_at")) or None,
        ),
    )
    return bool(getattr(cursor, "rowcount", 0))


def handle_experience_event(envelope: dict) -> int:
    """处理一条信封；返回写入条数（0 表示重复或无需处理）。"""
    if not isinstance(envelope, dict):
        raise ValueError("experience envelope must be an object")
    data = envelope.get("data")
    if not isinstance(data, dict):
        # relay 的正常信封一定是 data 对象；没有 data 的消息无法治理，直接丢弃。
        logger.warning("experience envelope without data: %s", envelope.get("id"))
        return 0
    tenant_id = _text(data.get("tenant_id"))
    if not tenant_id:
        raise ValueError("experience event has no tenant_id")
    from services.api import database

    db = database.connect(tenant_id)
    try:
        written = store_event(db, data)
        db.commit()
        return 1 if written else 0
    finally:
        db.close()


def handle_raw_message(body: bytes | str) -> int:
    """RabbitMQ 消息体 → 信封解析 → 处理；解析失败按 0 处理（不重试毒消息）。"""
    try:
        envelope = json.loads(body if isinstance(body, str) else body.decode("utf-8"))
    except (TypeError, ValueError):
        logger.warning("experience event body is not JSON; dropping")
        return 0
    return handle_experience_event(envelope)


def attempts_of(properties: Any) -> int:
    """读取重试次数；消息头缺失或非法时按 0 处理。"""
    headers = getattr(properties, "headers", None)
    if not isinstance(headers, dict):
        return 0
    try:
        return max(0, int(headers.get("x-attempts", 0)))
    except (TypeError, ValueError):
        return 0


def _republish(channel, body: bytes, attempt: int) -> None:
    """把失败消息重新投递到队尾并带上重试计数（不 requeue，避免队首阻塞）。"""
    import pika

    channel.basic_publish(
        exchange="",
        routing_key=QUEUE,
        body=body,
        properties=pika.BasicProperties(
            delivery_mode=2, headers={"x-attempts": attempt}
        ),
    )


def on_message(channel, method, properties, body) -> None:  # noqa: ANN001 - pika 回调签名
    """成功或放弃都 ack；失败按上限重投。"""
    try:
        written = handle_raw_message(body)
    except Exception:  # noqa: BLE001 - 落库失败要重试，不能丢证据
        attempt = attempts_of(properties) + 1
        if attempt >= MAX_ATTEMPTS:
            logger.exception(
                "experience event dropped after %s attempts", attempt
            )
        else:
            logger.warning(
                "experience event retry %s/%s", attempt, MAX_ATTEMPTS, exc_info=True
            )
            _republish(channel, body, attempt)
        channel.basic_ack(delivery_tag=method.delivery_tag)
        return
    logger.info("experience event stored=%s", written)
    channel.basic_ack(delivery_tag=method.delivery_tag)


def main() -> None:  # pragma: no cover - 需要 RabbitMQ 的部署路径
    import pika

    credentials = pika.PlainCredentials(
        os.getenv("IPX_RABBITMQ_USER", "guest"),
        os.getenv("IPX_RABBITMQ_PASSWORD", "guest"),
    )
    connection = pika.BlockingConnection(
        pika.ConnectionParameters(
            host=os.getenv("IPX_RABBITMQ_HOST", "localhost"),
            credentials=credentials,
        )
    )
    channel = connection.channel()
    channel.queue_declare(queue=QUEUE, durable=True)
    channel.basic_qos(prefetch_count=1)

    channel.basic_consume(queue=QUEUE, on_message_callback=on_message)
    logger.info("experience worker consuming %s", QUEUE)
    channel.start_consuming()


if __name__ == "__main__":  # pragma: no cover
    main()

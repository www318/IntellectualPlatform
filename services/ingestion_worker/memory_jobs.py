"""记忆/事实抽取任务的可靠消费端（Phase 5）。

消费 outbox relay 投递的 ``ipx.memory.extraction.requested.v1`` 事件，
补跑进程内快速路径漏掉的抽取（进程崩溃/RabbitMQ 暂断后的重放）。

幂等：``store_memory`` 按内容哈希去重、``fact_candidates`` 按 ``dedupe_hash``
去重，同一任务重复消费不会产生重复记忆或重复候选。

运行：``python3 -m services.ingestion_worker.memory_jobs``（队列 IPX_MEMORY_QUEUE，
默认 ipx.memory.events）。
"""
from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger("ipx.memory.worker")

QUEUE = os.getenv("IPX_MEMORY_QUEUE", "ipx.memory.events")
EVENT_TYPE = "ipx.memory.extraction.requested.v1"


def handle_memory_event(envelope: dict) -> int:
    """处理一条抽取任务信封；返回写入的记忆条数（失败返回 0 并记日志）。"""
    data = envelope.get("data") if isinstance(envelope, dict) else None
    if not isinstance(data, dict):
        logger.warning("memory event without data payload: %s", envelope.get("id") if isinstance(envelope, dict) else envelope)
        return 0
    tenant_id = str(data.get("tenant_id") or "")
    user_id = str(data.get("user_id") or "")
    run_id = str(data.get("run_id") or "")
    if not tenant_id or not user_id or not run_id:
        logger.warning("memory event missing tenant/user/run: %s", data)
        return 0
    from services.agent_runtime.memory import _extract_run_memories_task

    return _extract_run_memories_task(
        tenant_id, user_id,
        data.get("agent_id") or None,
        str(data.get("conversation_id") or ""),
        run_id,
        data.get("model_profile_id") or None,
    )


def handle_raw_message(body: bytes | str) -> int:
    """RabbitMQ 消息体 → 信封解析 → 处理；解析失败按 0 处理（不重试毒消息）。"""
    try:
        envelope = json.loads(body if isinstance(body, str) else body.decode("utf-8"))
    except (TypeError, ValueError):
        logger.warning("memory event body is not JSON; dropping")
        return 0
    return handle_memory_event(envelope)


def main() -> None:  # pragma: no cover - 需要 RabbitMQ 的部署路径
    import pika

    from services.outbox_relay.relay import build_envelope  # noqa: F401  保持信封约定一致

    credentials = pika.PlainCredentials(
        os.getenv("IPX_RABBITMQ_USER", "guest"),
        os.getenv("IPX_RABBITMQ_PASSWORD", "guest"),
    )
    connection = pika.BlockingConnection(pika.ConnectionParameters(
        host=os.getenv("IPX_RABBITMQ_HOST", "localhost"),
        credentials=credentials,
    ))
    channel = connection.channel()
    channel.queue_declare(queue=QUEUE, durable=True)
    channel.basic_qos(prefetch_count=1)

    def on_message(ch, method, properties, body):  # noqa: ANN001
        try:
            handle_raw_message(body)
            ch.basic_ack(delivery_tag=method.delivery_tag)
        except Exception:
            logger.exception("memory event handling failed; sending to retry")
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

    channel.basic_consume(queue=QUEUE, on_message_callback=on_message)
    logger.info("memory extraction worker consuming %s", QUEUE)
    channel.start_consuming()


if __name__ == "__main__":  # pragma: no cover
    main()

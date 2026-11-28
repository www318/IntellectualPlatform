from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from typing import Any

import httpx
from services.api.database import connect, is_postgres, set_tenant_context
from services.api.security import issue_token

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("ipx.feishu.worker")

EVENT_QUEUE = os.getenv("FEISHU_QUEUE", "ipx.feishu.events")
RETRY_QUEUE = os.getenv("FEISHU_RETRY_QUEUE", "ipx.feishu.retry")
DLQ_QUEUE = os.getenv("FEISHU_DLQ_QUEUE", "ipx.feishu.dlq")
API_BASE = os.getenv("IPX_API_URL", "http://api:8000").rstrip("/")
FEISHU_BASE = os.getenv("FEISHU_API_BASE_URL", "https://open.feishu.cn").rstrip("/")
MAX_RETRIES = int(os.getenv("FEISHU_MAX_RETRIES", "5"))
TOKEN_CACHE: dict[str, Any] = {"token": "", "expires_at": 0.0}


def claim_event(event_id: str, lease_seconds: int = 180) -> str:
    db = connect()
    try:
        inserted = db.execute("INSERT OR IGNORE INTO feishu_processed_events(event_id,status,lease_until) VALUES(?,'processing',?)", (event_id, int(time.time()) + lease_seconds)).rowcount
        row = db.execute("SELECT status,lease_until FROM feishu_processed_events WHERE event_id=?", (event_id,)).fetchone()
        if row["status"] == "processed":
            return "done"
        if row["status"] == "processing" and row["lease_until"] > int(time.time()) and inserted == 0:
            return "busy"
        db.execute("UPDATE feishu_processed_events SET status='processing',lease_until=?,error='',updated_at=CURRENT_TIMESTAMP WHERE event_id=?", (int(time.time()) + lease_seconds, event_id))
        db.commit()
        return "claimed"
    finally:
        db.close()


def complete_event(event_id: str, error: str = "") -> None:
    db = connect()
    try:
        if error:
            db.execute("UPDATE feishu_processed_events SET status='failed',error=?,lease_until=0,updated_at=CURRENT_TIMESTAMP WHERE event_id=?", (error[:1000], event_id))
        else:
            db.execute("UPDATE feishu_processed_events SET status='processed',error='',lease_until=0,completed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE event_id=?", (event_id,))
        db.commit()
    finally:
        db.close()


def event_identifier(event: dict[str, Any]) -> str:
    header = event.get("header") or {}
    return str(header.get("event_id") or event.get("uuid") or "")


def _message_question(message: dict[str, Any]) -> str:
    if message.get("message_type") != "text":
        return ""
    try:
        content = json.loads(message.get("content") or "{}")
    except json.JSONDecodeError:
        return ""
    return str(content.get("text", "")).strip()[:4000]


def _resolve_scope(open_id: str, chat_id: str, chat_type: str) -> dict[str, str] | None:
    db = connect()
    try:
        if is_postgres():
            row = db.execute(
                "SELECT * FROM ipx_feishu_resolve_scope(?,?,?)",
                (open_id, chat_id, chat_type in {"group", "topic_group"}),
            ).fetchone()
            if not row:
                return None
            return {"tenant_id": str(row["tenant_id"]), "user_id": str(row["user_id"]),
                    "knowledge_base_id": str(row["knowledge_base_id"])}
        mapping = db.execute("SELECT tenant_id,user_id,default_knowledge_base_id FROM feishu_user_mappings WHERE open_id=? AND enabled=TRUE", (open_id,)).fetchone()
        if not mapping:
            return None
        if chat_type in {"group", "topic_group"}:
            binding = db.execute("SELECT tenant_id,knowledge_base_id FROM feishu_chat_bindings WHERE chat_id=? AND enabled=TRUE", (chat_id,)).fetchone()
            if not binding or binding["tenant_id"] != mapping["tenant_id"]:
                return None
            kb_id = binding["knowledge_base_id"]
        else:
            kb_id = mapping["default_knowledge_base_id"]
            if not kb_id:
                return None
        kb = db.execute("SELECT id FROM knowledge_bases WHERE id=? AND tenant_id=?", (kb_id, mapping["tenant_id"])).fetchone()
        if not kb:
            return None
        return {"tenant_id": mapping["tenant_id"], "user_id": mapping["user_id"], "knowledge_base_id": kb_id}
    finally:
        db.close()


def _tenant_access_token(client: httpx.Client) -> str:
    if TOKEN_CACHE["token"] and TOKEN_CACHE["expires_at"] > time.time() + 60:
        return str(TOKEN_CACHE["token"])
    app_id, app_secret = os.getenv("FEISHU_APP_ID", ""), os.getenv("FEISHU_APP_SECRET", "")
    if not app_id or not app_secret:
        raise RuntimeError("FEISHU_APP_ID and FEISHU_APP_SECRET are required for reply delivery")
    response = client.post(f"{FEISHU_BASE}/open-apis/auth/v3/tenant_access_token/internal", json={"app_id": app_id, "app_secret": app_secret})
    response.raise_for_status()
    body = response.json()
    if body.get("code", 0) != 0 or not body.get("tenant_access_token"):
        raise RuntimeError("Feishu tenant access token request failed")
    TOKEN_CACHE["token"] = body["tenant_access_token"]
    TOKEN_CACHE["expires_at"] = time.time() + int(body.get("expire", 7200))
    return str(TOKEN_CACHE["token"])


def _send_reply(client: httpx.Client, message_id: str, event_id: str, text: str, tenant_id: str | None = None) -> None:
    request_id = hashlib.sha256(event_id.encode()).hexdigest()[:40]
    db = connect(tenant_id)
    try:
        inserted = db.execute(
            "INSERT OR IGNORE INTO feishu_message_deliveries(event_id,tenant_id,message_id,request_uuid,status) "
            "VALUES(?,?,?,?,'STARTED')", (event_id, tenant_id, message_id, request_id),
        ).rowcount
        db.commit()
        if not inserted:
            row = db.execute("SELECT status,message_id FROM feishu_message_deliveries WHERE event_id=?", (event_id,)).fetchone()
            if row["message_id"] != message_id:
                raise RuntimeError("Feishu event ID was reused for a different message")
            if row["status"] == "SENT":
                return
            raise RuntimeError("Feishu delivery has an uncertain outcome; manual reconciliation required")
        try:
            token = _tenant_access_token(client)
            content = json.dumps({"text": text[:12000]}, ensure_ascii=False)
            response = client.post(
                f"{FEISHU_BASE}/open-apis/im/v1/messages/{message_id}/reply",
                headers={"Authorization": f"Bearer {token}"},
                json={"msg_type": "text", "content": content, "uuid": request_id},
            )
            response.raise_for_status()
            if response.json().get("code") != 0:
                raise RuntimeError("Feishu send-message API returned an error")
        except Exception as error:
            db.execute("UPDATE feishu_message_deliveries SET status='UNCERTAIN',error=?,updated_at=CURRENT_TIMESTAMP WHERE event_id=?", (str(error)[:1000], event_id))
            db.commit()
            raise
        db.execute("UPDATE feishu_message_deliveries SET status='SENT',updated_at=CURRENT_TIMESTAMP WHERE event_id=?", (event_id,))
        db.commit()
    finally:
        db.close()


def process_message(event: dict[str, Any]) -> None:
    header = event.get("header") or {}
    event_type = header.get("event_type") or event.get("type")
    if event_type != "im.message.receive_v1":
        return
    payload = event.get("event") or {}
    message = payload.get("message") or {}
    sender = payload.get("sender") or {}
    sender_id = sender.get("sender_id") or {}
    question = _message_question(message)
    if not question:
        return
    open_id = str(sender_id.get("open_id") or "")
    chat_id = str(message.get("chat_id") or "")
    message_id = str(message.get("message_id") or "")
    chat_type = str(message.get("chat_type") or "p2p")
    event_id = event_identifier(event)
    scope = _resolve_scope(open_id, chat_id, chat_type)
    if not scope or not message_id:
        logger.warning("Ignored Feishu message without authorized user/chat mapping: event_id=%s", event_id)
        return

    token = issue_token(scope["user_id"], scope["tenant_id"])
    with httpx.Client(timeout=httpx.Timeout(20.0, connect=3.0), follow_redirects=False) as client:
        response = client.post(
            f"{API_BASE}/api/knowledge-bases/{scope['knowledge_base_id']}/agent",
            headers={"Authorization": f"Bearer {token}"},
            json={"question": question},
        )
        response.raise_for_status()
        result = response.json()
        reply = result.get("answer", "暂时无法生成回答。")
        citations = result.get("citations", [])
        sources = list(dict.fromkeys(str(item.get("filename", "")) for item in citations if item.get("filename")))
        if sources:
            reply += "\n\n来源：" + "、".join(sources[:5])
    _send_reply(client, message_id, event_id, reply, scope["tenant_id"])


def process_card_action(event: dict[str, Any]) -> None:
    if (event.get("header") or {}).get("event_type") != "card.action.trigger":
        return
    payload = event.get("event") or {}
    operator = payload.get("operator") or {}
    open_id = str(operator.get("open_id") or (operator.get("operator_id") or {}).get("open_id") or "")
    value = (payload.get("action") or {}).get("value") or {}
    approval_id = str(value.get("approval_id") or "")
    decision = str(value.get("decision") or "").upper()
    if not open_id or not approval_id or decision not in {"APPROVED", "REJECTED"}:
        raise ValueError("Invalid Feishu approval action")
    db = connect()
    try:
        if is_postgres():
            row = db.execute("SELECT * FROM ipx_feishu_approval_identity(?,?)", (open_id, approval_id)).fetchone()
            if not row:
                raise PermissionError("Feishu card operator is not the assigned approver")
            tenant_id, user_id = str(row["tenant_id"]), str(row["user_id"])
        else:
            row = db.execute(
                "SELECT a.tenant_id,a.approver_user_id,m.user_id FROM tool_approvals a "
                "JOIN feishu_user_mappings m ON m.tenant_id=a.tenant_id AND m.open_id=? AND m.enabled=TRUE "
                "JOIN feishu_approval_cards c ON c.approval_id=a.id AND c.approver_open_id=? "
                "WHERE a.id=? AND a.status='pending'",
                (open_id, open_id, approval_id),
            ).fetchone()
            if not row or row["user_id"] != row["approver_user_id"]:
                raise PermissionError("Feishu card operator is not the assigned approver")
            tenant_id, user_id = str(row["tenant_id"]), str(row["user_id"])
        token = issue_token(user_id, tenant_id)
    finally:
        db.close()
    with httpx.Client(timeout=httpx.Timeout(20.0, connect=3.0), follow_redirects=False) as client:
        response = client.post(
            f"{API_BASE}/api/tool-approvals/{approval_id}/decision",
            headers={"Authorization": f"Bearer {token}"},
            json={"decision": decision.lower(), "reason": "Feishu card action"},
        )
        response.raise_for_status()


def _retry_message(channel, method, properties, body, retries: int, error: str) -> None:
    import pika

    event_id = properties.message_id or "unknown"
    headers = dict(properties.headers or {})
    if retries >= MAX_RETRIES:
        channel.basic_publish("", DLQ_QUEUE, body, pika.BasicProperties(delivery_mode=2, message_id=event_id, headers={**headers, "x-ipx-failure": error[:200]}, content_type="application/json"))
    else:
        channel.basic_publish("", RETRY_QUEUE, body, pika.BasicProperties(delivery_mode=2, message_id=event_id, headers={**headers, "x-ipx-retries": retries + 1}, content_type="application/json", expiration="5000"))
    channel.basic_ack(method.delivery_tag)


def _event_callback(channel, method, properties, body):
    event_id = properties.message_id or ""
    retries = int((properties.headers or {}).get("x-ipx-retries", 0))
    if not event_id:
        _retry_message(channel, method, properties, body, MAX_RETRIES, "missing event id")
        return
    state = claim_event(event_id)
    if state == "done":
        channel.basic_ack(method.delivery_tag)
        return
    if state == "busy":
        _retry_message(channel, method, properties, body, retries, "event processing lease is active")
        return
    try:
        event = json.loads(body)
        process_card_action(event)
        process_message(event)
        complete_event(event_id)
        channel.basic_ack(method.delivery_tag)
    except Exception as error:
        complete_event(event_id, str(error))
        logger.exception("Feishu event processing failed event_id=%s retry=%d", event_id, retries)
        _retry_message(channel, method, properties, body, retries, str(error))


def main() -> None:
    import pika

    url = os.getenv("RABBITMQ_URL", "amqp://ipx:ipx-local-change-me@rabbitmq:5672/")
    while True:
        try:
            connection = pika.BlockingConnection(pika.URLParameters(url))
            channel = connection.channel()
            # RabbitMQ's default exchange is built in and cannot be declared.
            channel.queue_declare(queue=EVENT_QUEUE, durable=True)
            channel.queue_declare(queue=DLQ_QUEUE, durable=True)
            channel.queue_declare(queue=RETRY_QUEUE, durable=True, arguments={"x-message-ttl": 5000, "x-dead-letter-exchange": "", "x-dead-letter-routing-key": EVENT_QUEUE})
            channel.basic_qos(prefetch_count=1)
            logger.info("Feishu worker consuming queue=%s", EVENT_QUEUE)
            from services.feishu_connector.approval_cards import deliver_pending_cards
            for method, properties, body in channel.consume(EVENT_QUEUE, auto_ack=False, inactivity_timeout=5):
                if method is not None:
                    _event_callback(channel, method, properties, body)
                try:
                    deliver_pending_cards()
                except Exception:
                    logger.exception("Feishu approval card delivery failed; will retry on next poll")
        except Exception:
            logger.exception("Feishu worker connection failed; retrying")
            time.sleep(3)


if __name__ == "__main__":
    main()

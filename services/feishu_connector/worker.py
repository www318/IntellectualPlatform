"""飞书事件消费 worker（流水线的下游）。

上游由 services/feishu-connector/main.go 验签后写入 ipx.feishu.events；本进程
只负责去重/租约、问答、卡片与审批回写。不要在这里重复实现验签或 WebSocket
入口，也不要把 Go 入口合并进来：两者依赖不同（无状态 ingress vs 有状态 DB）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from services.api.database import connect, set_tenant_context
from services.api import identity
from services.api.secrets import validate_startup
from services.feishu_connector.cards import build_answer_card, clean_filename

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("ipx.feishu.worker")

EVENT_QUEUE = os.getenv("FEISHU_QUEUE", "ipx.feishu.events")
RETRY_QUEUE = os.getenv("FEISHU_RETRY_QUEUE", "ipx.feishu.retry")
DLQ_QUEUE = os.getenv("FEISHU_DLQ_QUEUE", "ipx.feishu.dlq")
API_BASE = os.getenv("IPX_API_URL", "http://api:8000").rstrip("/")
FEISHU_BASE = os.getenv("FEISHU_API_BASE_URL", "https://open.feishu.cn").rstrip("/")
MAX_RETRIES = int(os.getenv("FEISHU_MAX_RETRIES", "5"))
MAX_DELIVERY_ATTEMPTS = int(os.getenv("FEISHU_MAX_DELIVERY_ATTEMPTS", "10"))
POLL_ENABLED = os.getenv("FEISHU_POLL_ENABLED", "false").lower() in {"1", "true", "yes"}
TOKEN_CACHE: dict[str, Any] = {"token": "", "expires_at": 0.0}
#: (tenant, user) -> (access token, unix expiry). Tokens come from the identity
#: service, so the worker holds no signing key of its own.
USER_TOKENS: dict[tuple[str, str], tuple[str, float]] = {}
POLL_INITIALIZED: set[str] = set()
TERMINAL_EVENT_STATUS = "dropped"


class FeishuDeliveryError(RuntimeError):
    """Feishu reply delivery failed and may be retried."""


class FeishuDeliveryPermanentError(FeishuDeliveryError):
    """Feishu reply delivery exhausted its retry budget and must not be retried."""


def claim_event(event_id: str, lease_seconds: int = 180) -> str:
    db = connect()
    try:
        inserted = db.execute("INSERT INTO feishu_processed_events(event_id,status,lease_until) VALUES(?,'processing',?) ON CONFLICT DO NOTHING", (event_id, int(time.time()) + lease_seconds)).rowcount
        row = db.execute("SELECT status,lease_until FROM feishu_processed_events WHERE event_id=?", (event_id,)).fetchone()
        if row["status"] in {"processed", TERMINAL_EVENT_STATUS}:
            return "done"
        if row["status"] == "processing" and row["lease_until"] > int(time.time()) and inserted == 0:
            return "busy"
        db.execute("UPDATE feishu_processed_events SET status='processing',lease_until=?,error='',updated_at=CURRENT_TIMESTAMP WHERE event_id=?", (int(time.time()) + lease_seconds, event_id))
        db.commit()
        return "claimed"
    finally:
        db.close()


def complete_event(event_id: str, error: str = "", final: bool = False) -> None:
    db = connect()
    try:
        if final:
            db.execute("UPDATE feishu_processed_events SET status=?,error=?,lease_until=0,updated_at=CURRENT_TIMESTAMP WHERE event_id=?", (TERMINAL_EVENT_STATUS, error[:1000], event_id))
        elif error:
            db.execute("UPDATE feishu_processed_events SET status='failed',error=?,lease_until=0,updated_at=CURRENT_TIMESTAMP WHERE event_id=?", (error[:1000], event_id))
        else:
            db.execute("UPDATE feishu_processed_events SET status='processed',error='',lease_until=0,completed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE event_id=?", (event_id,))
        db.commit()
    finally:
        db.close()


def _user_token(tenant_id: str, user_id: str) -> str:
    """Access token for a Feishu-mapped user, obtained from the identity service."""
    cache_key = (str(tenant_id), str(user_id))
    cached = USER_TOKENS.get(cache_key)
    if cached and cached[1] > time.time():
        return cached[0]
    token, expires_in = identity.service_token(tenant_id, user_id)
    # Refresh a minute early so a token cannot expire mid-request.
    USER_TOKENS[cache_key] = (token, time.time() + max(expires_in - 60, 0))
    return token


def event_identifier(event: dict[str, Any]) -> str:
    header = event.get("header") or {}
    return str(header.get("event_id") or event.get("uuid") or "")


def delivery_identifier(event: dict[str, Any], fallback: str = "") -> str:
    message_id = str(((event.get("event") or {}).get("message") or {}).get("message_id") or "")
    return f"message:{message_id}" if message_id else (event_identifier(event) or fallback)


def history_item_event(item: dict[str, Any]) -> dict[str, Any]:
    sender = item.get("sender") or {}
    return {
        "schema": "2.0",
        "header": {"event_id": f"poll:{item.get('message_id', '')}", "event_type": "im.message.receive_v1"},
        "event": {
            "sender": {"sender_id": {"open_id": sender.get("id", "")}, "sender_type": sender.get("sender_type", "")},
            "message": {
                "message_id": item.get("message_id", ""), "chat_id": item.get("chat_id", ""),
                "chat_type": item.get("chat_type", "p2p"), "message_type": item.get("msg_type", ""),
                "content": (item.get("body") or {}).get("content", ""),
            },
        },
    }


def poll_feishu_messages() -> None:
    if not POLL_ENABLED:
        return
    db = connect()
    try:
        # Cross-tenant chat discovery stays inside one owner-run function.
        chats = [str(row["chat_id"]) for row in db.execute("SELECT * FROM ipx_feishu_poll_chats()").fetchall()]
    finally:
        db.close()
    if not chats:
        return
    with httpx.Client(timeout=httpx.Timeout(15.0, connect=3.0)) as client:
        token = _tenant_access_token(client)
        for chat_id in chats:
            response = client.get(
                f"{FEISHU_BASE}/open-apis/im/v1/messages",
                params={"container_id_type": "chat", "container_id": chat_id, "sort_type": "ByCreateTimeDesc", "page_size": 20},
                headers={"Authorization": f"Bearer {token}"},
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("code", 0) != 0:
                raise RuntimeError(f"Feishu message history failed: {payload.get('msg', 'unknown error')}")
            items = [item for item in (payload.get("data") or {}).get("items", []) if (item.get("sender") or {}).get("sender_type") == "user"]
            items.sort(key=lambda item: int(item.get("create_time") or 0))
            if chat_id not in POLL_INITIALIZED:
                items = items[-1:]
                POLL_INITIALIZED.add(chat_id)
            for item in items:
                event = history_item_event(item)
                event_id = delivery_identifier(event)
                state = claim_event(event_id)
                if state != "claimed":
                    continue
                try:
                    process_message(event)
                    complete_event(event_id)
                    logger.info("Polled Feishu message processed message_id=%s", item.get("message_id"))
                except FeishuDeliveryPermanentError as error:
                    complete_event(event_id, str(error), final=True)
                    logger.error("Polled Feishu message dropped message_id=%s error=%s", item.get("message_id"), error)
                except Exception as error:
                    complete_event(event_id, str(error))
                    logger.exception("Polled Feishu message failed message_id=%s", item.get("message_id"))


CONVERSATION_TTL_MINUTES = int(os.getenv("IPX_FEISHU_CONVERSATION_TTL_MINUTES", "30") or 30)
ATTACHMENT_MAX_BYTES = int(os.getenv("IPX_UPLOAD_MAX_BYTES", str(20 * 1024 * 1024)) or 20 * 1024 * 1024)
#: Only formats the ingestion pipeline can actually parse.
ATTACHMENT_TYPES = {"pdf": "application/pdf", "md": "text/markdown", "txt": "text/plain"}


def _parse_timestamp(value: Any) -> float:
    """ParseSQLite's ``YYYY-MM-DD HH:MM:SS`` (UTC) and PostgreSQL's ISO output.

    SQLite's CURRENT_TIMESTAMP is UTC without a zone marker, so treating it as
    local time would make every conversation look eight hours old in CST.
    """
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value or "").strip()
        if not text:
            return 0.0
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return 0.0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def _conversation_for(db, tenant_id: str, chat_id: str, open_id: str) -> str | None:
    """Reuse the chat's conversation while it is fresh, so follow-ups keep context."""
    row = db.execute(
        "SELECT conversation_id,updated_at FROM feishu_conversations WHERE tenant_id=? AND chat_id=? AND open_id=?",
        (tenant_id, chat_id, open_id),
    ).fetchone()
    if not row:
        return None
    age_minutes = (time.time() - _parse_timestamp(row["updated_at"])) / 60
    if age_minutes > CONVERSATION_TTL_MINUTES:
        return None
    return str(row["conversation_id"])


def _remember_conversation(db, tenant_id: str, chat_id: str, open_id: str, conversation_id: str) -> None:
    db.execute(
        "INSERT INTO feishu_conversations(tenant_id,chat_id,open_id,conversation_id,updated_at) "
        "VALUES(?,?,?,?,CURRENT_TIMESTAMP) "
        "ON CONFLICT(tenant_id,chat_id,open_id) DO UPDATE SET "
        "conversation_id=excluded.conversation_id, updated_at=CURRENT_TIMESTAMP",
        (tenant_id, chat_id, open_id, conversation_id),
    )
    db.commit()


def _message_attachment(message: dict[str, Any]) -> dict[str, str] | None:
    """Describe a file/image message, or ``None`` for text messages."""
    message_type = str(message.get("message_type") or "")
    if message_type not in {"file", "image"}:
        return None
    try:
        content = json.loads(message.get("content") or "{}")
    except json.JSONDecodeError:
        return None
    if message_type == "image":
        return {"kind": "image", "file_key": str(content.get("image_key") or ""), "name": ""}
    return {
        "kind": "file",
        "file_key": str(content.get("file_key") or ""),
        "name": str(content.get("file_name") or ""),
    }


def _download_resource(client: httpx.Client, message_id: str, file_key: str, kind: str) -> bytes:
    token = _tenant_access_token(client)
    response = client.get(
        f"{FEISHU_BASE}/open-apis/im/v1/messages/{message_id}/resources/{file_key}",
        params={"type": "image" if kind == "image" else "file"},
        headers={"Authorization": f"Bearer {token}"},
    )
    response.raise_for_status()
    return response.content


def _upload_document(client: httpx.Client, token: str, knowledge_base_id: str, filename: str,
                     payload: bytes, media_type: str) -> dict[str, Any]:
    response = client.post(
        f"{API_BASE}/api/knowledge-bases/{knowledge_base_id}/documents",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": (filename, payload, media_type)},
    )
    response.raise_for_status()
    return response.json()


def _attachment_error(attachment: dict[str, str]) -> str:
    """Message to reply with when the attachment cannot be ingested, else ''."""
    if attachment["kind"] == "image":
        return "暂不支持图片消息，请把内容发成 PDF、Markdown 或 TXT 文件。"
    suffix = attachment["name"].lower().rsplit(".", 1)[-1] if "." in attachment["name"] else ""
    if suffix not in ATTACHMENT_TYPES:
        return "只支持 PDF、Markdown、TXT 三种文件，其他格式请先转换。"
    return ""


def _message_question(message: dict[str, Any]) -> str:
    if message.get("message_type") != "text":
        return ""
    try:
        content = json.loads(message.get("content") or "{}")
    except json.JSONDecodeError:
        return ""
    return str(content.get("text", "")).strip()[:4000]


def _handle_attachment(client: httpx.Client, attachment: dict[str, str], message_id: str,
                       event_id: str, scope: dict[str, str], token: str) -> None:
    """Ingest a file sent to the bot into the chat's bound knowledge base."""
    tenant_id = scope["tenant_id"]
    problem = _attachment_error(attachment)
    if problem:
        _send_reply(client, message_id, event_id, problem, tenant_id)
        return

    try:
        payload = _download_resource(client, message_id, attachment["file_key"], attachment["kind"])
    except Exception:
        logger.exception("Feishu attachment download failed message_id=%s", message_id)
        _send_reply(client, message_id, event_id, "文件下载失败，请重新发送一次。", tenant_id)
        return
    if len(payload) > ATTACHMENT_MAX_BYTES:
        _send_reply(
            client, message_id, event_id,
            f"文件超过 {ATTACHMENT_MAX_BYTES // (1024 * 1024)}MB 上限，请拆分后再发。", tenant_id,
        )
        return

    filename = attachment["name"] or "attachment.txt"
    media_type = ATTACHMENT_TYPES[filename.lower().rsplit(".", 1)[-1]]
    try:
        stored = _upload_document(client, token, scope["knowledge_base_id"], filename, payload, media_type)
    except httpx.HTTPStatusError as error:
        detail = ""
        try:
            detail = str(error.response.json().get("detail") or "")
        except Exception:
            detail = error.response.text[:200]
        logger.warning("Feishu attachment rejected message_id=%s status=%s detail=%s",
                       message_id, error.response.status_code, detail)
        _send_reply(client, message_id, event_id, f"文件未能入库：{detail or '服务暂时不可用'}", tenant_id)
        return
    except Exception:
        logger.exception("Feishu attachment upload failed message_id=%s", message_id)
        _send_reply(client, message_id, event_id, "文件入库失败，请稍后重试。", tenant_id)
        return

    status = str(stored.get("status") or "unknown")
    version = stored.get("version")
    reply = f"已收到《{filename}》（v{version}，状态：{status}）。现在可以直接问我它相关的问题。"
    _send_reply(client, message_id, event_id, reply, tenant_id)


def _resolve_scope(open_id: str, chat_id: str, chat_type: str) -> dict[str, str] | None:
    db = connect()
    try:
        # One owner-run function resolves open_id + chat to a tenant, because the
        # mapping cannot be read before the tenant is known (RLS).
        row = db.execute(
            "SELECT * FROM ipx_feishu_resolve_scope(?,?,?)",
            (open_id, chat_id, chat_type in {"group", "topic_group"}),
        ).fetchone()
        if not row:
            return None
        return {"tenant_id": str(row["tenant_id"]), "user_id": str(row["user_id"]),
                "knowledge_base_id": str(row["knowledge_base_id"])}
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


#: Receipt emoji; valid names are listed in the Feishu "Emoji copy" reference.
ACK_EMOJI = "THINKING"
#: Another identical reaction request is still in flight; harmless, not an error.
REACTION_IN_FLIGHT = 231015


def _add_reaction(client: httpx.Client, message_id: str) -> str | None:
    """Best-effort receipt so the user sees the bot picked the question up.

    A missing reaction scope must never break the answer itself, so failures
    are logged and swallowed. Returns the reaction id so it can be withdrawn
    once the answer has been delivered.
    """
    try:
        token = _tenant_access_token(client)
        body = client.post(
            f"{FEISHU_BASE}/open-apis/im/v1/messages/{message_id}/reactions",
            headers={"Authorization": f"Bearer {token}"},
            json={"reaction_type": {"emoji_type": ACK_EMOJI}},
        ).json()
        code = body.get("code")
        if code == REACTION_IN_FLIGHT:
            return None
        if code != 0:
            logger.warning("Feishu reaction rejected message_id=%s code=%s msg=%s",
                           message_id, code, body.get("msg"))
            return None
        return str((body.get("data") or {}).get("reaction_id") or "") or None
    except Exception as error:  # noqa: BLE001 - receipt is optional
        logger.warning("Feishu reaction failed message_id=%s: %s", message_id, error)
        return None


def _remove_reaction(client: httpx.Client, message_id: str, reaction_id: str | None) -> None:
    """Withdraw the receipt after the answer is out; cleanup failures are quiet."""
    if not reaction_id:
        return
    try:
        token = _tenant_access_token(client)
        body = client.delete(
            f"{FEISHU_BASE}/open-apis/im/v1/messages/{message_id}/reactions/{reaction_id}",
            headers={"Authorization": f"Bearer {token}"},
        ).json()
        if body.get("code") != 0:
            logger.info("Feishu reaction cleanup skipped message_id=%s code=%s",
                        message_id, body.get("code"))
    except Exception as error:  # noqa: BLE001 - cleanup is best effort
        logger.info("Feishu reaction cleanup failed message_id=%s: %s", message_id, error)


def _citation_sources(citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per cited document: order, filename and cited pages."""
    order: list[str] = []
    files: dict[str, dict[str, Any]] = {}
    for item in citations or []:
        document_id = str(item.get("document_id") or "")
        if not document_id:
            continue
        if document_id not in files:
            order.append(document_id)
            files[document_id] = {
                "document_id": document_id,
                "name": clean_filename(str(item.get("filename") or document_id)),
                "pages": [],
            }
        start, end = item.get("page_start"), item.get("page_end")
        if start:
            label = str(start) if not end or start == end else f"{start}-{end}"
            if label not in files[document_id]["pages"]:
                files[document_id]["pages"].append(label)
    sources: list[dict[str, Any]] = []
    for index, document_id in enumerate(order[:5], start=1):
        entry = files[document_id]
        entry["index"] = index
        sources.append(entry)
    return sources


def _open_source_file(payload: dict[str, Any], open_id: str, value: dict[str, Any]) -> None:
    """Send one cited document into the chat, only after the user clicks it."""
    chat_id = str((payload.get("context") or {}).get("open_chat_id") or "")
    document_id = str(value.get("document_id") or "")
    name = str(value.get("name") or "document.pdf")
    if not open_id or not chat_id or not document_id:
        raise ValueError("Invalid Feishu source action")
    scope = _resolve_scope(open_id, chat_id, True)
    if not scope:
        raise PermissionError("Feishu card operator has no user/chat mapping")
    token = _user_token(scope["tenant_id"], scope["user_id"])
    with httpx.Client(timeout=httpx.Timeout(60.0, connect=3.0), follow_redirects=False) as client:
        download = client.get(
            f"{API_BASE}/api/documents/{document_id}/content",
            headers={"Authorization": f"Bearer {token}"},
        )
        if download.status_code != 200 or not download.content:
            logger.info("Feishu source skipped document_id=%s status=%s", document_id, download.status_code)
            return
        body = download.content
        if len(body) > 30 * 1024 * 1024:
            logger.info("Feishu source skipped oversized document_id=%s", document_id)
            return
        tenant_token = _tenant_access_token(client)
        uploaded = client.post(
            f"{FEISHU_BASE}/open-apis/im/v1/files",
            headers={"Authorization": f"Bearer {tenant_token}"},
            files={"file": (name, body, "application/pdf")},
            data={"file_type": "pdf", "file_name": name},
        ).json()
        file_key = str((uploaded.get("data") or {}).get("file_key") or "")
        if uploaded.get("code") != 0 or not file_key:
            logger.warning("Feishu source upload rejected code=%s msg=%s",
                           uploaded.get("code"), uploaded.get("msg"))
            return
        client.post(
            f"{FEISHU_BASE}/open-apis/im/v1/messages?receive_id_type=chat_id",
            headers={"Authorization": f"Bearer {tenant_token}"},
            json={"receive_id": chat_id, "msg_type": "file",
                  "content": json.dumps({"file_key": file_key}, ensure_ascii=False)},
        )


def _send_reply(client: httpx.Client, message_id: str, event_id: str, text: str,
                tenant_id: str | None = None, card: dict[str, Any] | None = None) -> None:
    request_id = hashlib.sha256(event_id.encode()).hexdigest()[:40]
    db = connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO feishu_message_deliveries(event_id,tenant_id,message_id,request_uuid,status) "
            "VALUES(?,?,?,?,'STARTED') ON CONFLICT DO NOTHING", (event_id, tenant_id, message_id, request_id),
        )
        db.commit()
        row = db.execute(
            "SELECT status,message_id,request_uuid,attempts FROM feishu_message_deliveries WHERE event_id=?",
            (event_id,),
        ).fetchone()
        if not row:
            raise FeishuDeliveryError("Feishu delivery ledger row could not be created")
        if row["message_id"] != message_id:
            raise FeishuDeliveryError("Feishu event ID was reused for a different message")
        if row["status"] == "SENT":
            return
        if row["attempts"] >= MAX_DELIVERY_ATTEMPTS:
            raise FeishuDeliveryPermanentError(
                f"Feishu reply delivery gave up after {row['attempts']} attempts: {row['status']}"
            )
        # Reuse the original uuid: the Feishu reply API treats it as an
        # idempotency key, so retries after an UNKNOWN outcome are safe.
        request_id = str(row["request_uuid"])
        db.execute(
            "UPDATE feishu_message_deliveries SET status='STARTED',attempts=attempts+1,error='',updated_at=CURRENT_TIMESTAMP WHERE event_id=?",
            (event_id,),
        )
        db.commit()
        try:
            token = _tenant_access_token(client)
            if card is not None:
                msg_type = "interactive"
                content = json.dumps(card, ensure_ascii=False)
            else:
                msg_type = "text"
                content = json.dumps({"text": text[:12000]}, ensure_ascii=False)
            response = client.post(
                f"{FEISHU_BASE}/open-apis/im/v1/messages/{message_id}/reply",
                headers={"Authorization": f"Bearer {token}"},
                json={"msg_type": msg_type, "content": content, "uuid": request_id},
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


def _record_approval_origin(approval_id: str, tenant_id: str, chat_id: str, message_id: str, open_id: str) -> None:
    """Remember which message to answer once the approval is decided."""
    db = connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO feishu_approval_origins"
            "(approval_id,tenant_id,chat_id,message_id,requester_open_id) VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",
            (approval_id, tenant_id, chat_id, message_id, open_id),
        )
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
    attachment = _message_attachment(message)
    question = "" if attachment else _message_question(message)
    if not attachment and not question:
        return
    open_id = str(sender_id.get("open_id") or "")
    chat_id = str(message.get("chat_id") or "")
    message_id = str(message.get("message_id") or "")
    chat_type = str(message.get("chat_type") or "p2p")
    event_id = delivery_identifier(event)
    scope = _resolve_scope(open_id, chat_id, chat_type)
    if not scope or not message_id:
        logger.warning("Ignored Feishu message without authorized user/chat mapping: event_id=%s", event_id)
        return

    token = _user_token(scope["tenant_id"], scope["user_id"])
    with httpx.Client(timeout=httpx.Timeout(60.0, connect=3.0), follow_redirects=False) as client:
        if attachment:
            _handle_attachment(client, attachment, message_id, event_id, scope, token)
            return

        reaction_id = _add_reaction(client, message_id)
        db = connect(scope["tenant_id"])
        try:
            conversation_id = _conversation_for(db, scope["tenant_id"], chat_id, open_id)
        finally:
            db.close()
        request_body: dict[str, Any] = {"question": question}
        if conversation_id:
            # Follow-up questions keep their context ("那第二季度呢?").
            request_body["conversation_id"] = conversation_id
        response = client.post(
            f"{API_BASE}/api/knowledge-bases/{scope['knowledge_base_id']}/agent",
            headers={"Authorization": f"Bearer {token}"},
            json=request_body,
        )
        response.raise_for_status()
        result = response.json()
        new_conversation = str(result.get("conversation_id") or "")
        if new_conversation:
            db = connect(scope["tenant_id"])
            try:
                _remember_conversation(db, scope["tenant_id"], chat_id, open_id, new_conversation)
            finally:
                db.close()
        if result.get("status") == "waiting_approval":
            # The run stopped on the approval gate. Remember the message so the
            # poll loop can deliver the outcome after a human decides.
            approval_id = str(result.get("approval_id") or "")
            if approval_id:
                _record_approval_origin(approval_id, scope["tenant_id"], chat_id, message_id, open_id)
            _send_reply(
                client, message_id, event_id,
                "这个问题需要执行高风险工具，已提交审批。审批通过后我会在这里回复结果。",
                scope["tenant_id"],
            )
            _remove_reaction(client, message_id, reaction_id)
            return
        reply = result.get("answer", "暂时无法生成回答。")
        citations = result.get("citations", [])
        sources = _citation_sources(citations)
        card = build_answer_card(reply, sources, question)
        _send_reply(client, message_id, event_id, reply, scope["tenant_id"], card=card)
        _remove_reaction(client, message_id, reaction_id)


def process_card_action(event: dict[str, Any]) -> None:
    if (event.get("header") or {}).get("event_type") != "card.action.trigger":
        return
    payload = event.get("event") or {}
    operator = payload.get("operator") or {}
    open_id = str(operator.get("open_id") or (operator.get("operator_id") or {}).get("open_id") or "")
    value = (payload.get("action") or {}).get("value") or {}
    if value.get("action") == "open_source":
        _open_source_file(payload, open_id, value)
        return
    approval_id = str(value.get("approval_id") or "")
    decision = str(value.get("decision") or "").upper()
    if not open_id or not approval_id or decision not in {"APPROVED", "REJECTED"}:
        raise ValueError("Invalid Feishu approval action")
    db = connect()
    try:
        row = db.execute("SELECT * FROM ipx_feishu_approval_identity(?,?)", (open_id, approval_id)).fetchone()
        if not row:
            raise PermissionError("Feishu card operator is not the assigned approver")
        tenant_id, user_id = str(row["tenant_id"]), str(row["user_id"])
        token = _user_token(tenant_id, user_id)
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
    fallback_id = properties.message_id or ""
    retries = int((properties.headers or {}).get("x-ipx-retries", 0))
    if not fallback_id:
        _retry_message(channel, method, properties, body, MAX_RETRIES, "missing event id")
        return
    try:
        event = json.loads(body)
    except Exception as error:
        _retry_message(channel, method, properties, body, MAX_RETRIES, f"invalid event JSON: {error}")
        return
    event_id = delivery_identifier(event, fallback_id)
    state = claim_event(event_id)
    if state == "done":
        channel.basic_ack(method.delivery_tag)
        return
    if state == "busy":
        _retry_message(channel, method, properties, body, retries, "event processing lease is active")
        return
    try:
        process_card_action(event)
        process_message(event)
        complete_event(event_id)
        channel.basic_ack(method.delivery_tag)
    except FeishuDeliveryPermanentError as error:
        complete_event(event_id, str(error), final=True)
        logger.error("Feishu event dropped event_id=%s error=%s", event_id, error)
        channel.basic_ack(method.delivery_tag)
    except Exception as error:
        complete_event(event_id, str(error))
        logger.exception("Feishu event processing failed event_id=%s retry=%d", event_id, retries)
        _retry_message(channel, method, properties, body, retries, str(error))


def main() -> None:
    # 用户令牌经 identity.service_token 签发，需要 IPX_INTERNAL_HMAC_SECRET。
    # 必须放在重连循环之外：strict 模式下缺密钥要让进程直接退出，不能被下面
    # 的 `except Exception` 吞掉后无限重试。
    validate_startup(required=("IPX_INTERNAL_HMAC_SECRET",))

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
            from services.feishu_connector.approval_cards import deliver_approval_results, deliver_pending_cards
            for method, properties, body in channel.consume(EVENT_QUEUE, auto_ack=False, inactivity_timeout=5):
                if method is not None:
                    _event_callback(channel, method, properties, body)
                try:
                    deliver_pending_cards()
                except Exception:
                    logger.exception("Feishu approval card delivery failed; will retry on next poll")
                try:
                    deliver_approval_results()
                except Exception:
                    logger.exception("Feishu approval result delivery failed; will retry on next poll")
                try:
                    poll_feishu_messages()
                except Exception:
                    logger.exception("Feishu message history polling failed; will retry on next poll")
        except Exception:
            logger.exception("Feishu worker connection failed; retrying")
            time.sleep(3)


if __name__ == "__main__":
    main()

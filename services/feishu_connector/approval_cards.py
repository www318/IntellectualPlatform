from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

import httpx

from services.api.database import connect, set_tenant_context
from services.feishu_connector.worker import FEISHU_BASE, _send_reply, _tenant_access_token

logger = logging.getLogger("ipx.feishu.approval_cards")


def redact(value: Any, key: str = "") -> Any:
    if any(part in key.lower() for part in ("secret", "token", "password", "key", "credential", "authorization", "email", "recipient", "phone", "address")):
        return "[已脱敏]"
    if isinstance(value, dict):
        return {name: redact(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def build_card(approval: dict[str, Any]) -> dict[str, Any]:
    raw_arguments = approval["arguments_json"]
    # JSONB comes back decoded from PostgreSQL and as text from SQLite.
    arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
    safe_args = json.dumps(redact(arguments), ensure_ascii=False, default=str)[:1200]
    details = f"工具：{approval['tool_name']}\n风险：{approval['risk_level']}\n截止：{approval['expires_at']}\n参数：{safe_args}"
    # Ids are uuid.UUID on PostgreSQL; the card payload must be JSON-serialisable.
    approval_id = str(approval["id"])
    return {
        "header": {"title": {"tag": "plain_text", "content": "IPX 工具执行审批"}, "template": "orange"},
        "elements": [
            {"tag": "div", "text": {"tag": "plain_text", "content": details}},
            {"tag": "action", "actions": [
                {"tag": "button", "text": {"tag": "plain_text", "content": "同意"}, "type": "primary", "value": {"approval_id": approval_id, "decision": "APPROVED"}},
                {"tag": "button", "text": {"tag": "plain_text", "content": "拒绝"}, "type": "danger", "value": {"approval_id": approval_id, "decision": "REJECTED"}},
            ]},
        ],
    }


def _result_text(row: dict[str, Any]) -> str:
    decision = str(row.get("decision") or "")
    if decision == "rejected":
        return "审批已拒绝，未执行该工具。"
    if decision == "expired":
        return "审批已超时，未执行该工具。"
    if decision != "approved":
        return "审批已处理。"
    payload = row.get("result_json")
    if isinstance(payload, str) and payload:
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            payload = None
    if isinstance(payload, dict) and payload.get("answer"):
        return str(payload["answer"])[:12000]
    if row.get("error"):
        return f"审批已通过，但工具执行失败：{str(row['error'])[:200]}"
    return "审批已通过，工具执行完成。"


def deliver_approval_results() -> int:
    """Answer the original Feishu message once its approval is decided.

    A chat-triggered high-risk tool pauses the run; the requester was told to
    wait. This loop closes that loop by replying with the tool result (or the
    rejection) to the very message that started the run.
    """
    db = connect()
    try:
        rows = db.execute("SELECT * FROM ipx_feishu_pending_approval_results()").fetchall()
        sent = 0
        with httpx.Client(timeout=httpx.Timeout(10.0, connect=3.0), follow_redirects=False) as client:
            for row in rows:
                entry = dict(row)
                # 审批表态先于工具执行落库：执行中的 result_json 是 '{}'，
                # 若此刻回复并标记已通知，真正的工具结果会被永久丢掉。
                if entry["decision"] == "approved" and entry.get("execution_status") not in {"completed", "failed"}:
                    continue
                _send_reply(
                    client, str(entry["message_id"]),
                    f"approval-result:{entry['approval_id']}",
                    _result_text(entry), str(entry["tenant_id"]),
                )
                set_tenant_context(db, str(entry["tenant_id"]))
                db.execute(
                    "UPDATE feishu_approval_origins SET notified_at=CURRENT_TIMESTAMP WHERE approval_id=?",
                    (entry["approval_id"],),
                )
                db.commit()
                sent += 1
        return sent
    finally:
        db.close()


def deliver_pending_cards() -> int:
    db = connect()
    try:
        rows = db.execute("SELECT * FROM ipx_feishu_pending_approval_cards()").fetchall()
        sent = 0
        with httpx.Client(timeout=httpx.Timeout(10.0, connect=3.0), follow_redirects=False) as client:
            for row in rows:
                approval = dict(row)
                expires_at = approval["expires_at"]
                if isinstance(expires_at, str):
                    expires_at = datetime.fromisoformat(expires_at)
                if expires_at <= datetime.now(UTC):
                    continue
                token = _tenant_access_token(client)
                response = client.post(
                    f"{FEISHU_BASE}/open-apis/im/v1/messages",
                    params={"receive_id_type": "open_id"},
                    headers={"Authorization": f"Bearer {token}"},
                    json={"receive_id": approval["open_id"], "msg_type": "interactive", "content": json.dumps(build_card(approval), ensure_ascii=False), "uuid": str(approval["id"])},
                )
                response.raise_for_status()
                payload = response.json()
                if payload.get("code") != 0 or not (payload.get("data") or {}).get("message_id"):
                    raise RuntimeError("Feishu approval card delivery was not confirmed")
                set_tenant_context(db, str(approval["tenant_id"]))
                db.execute("INSERT INTO feishu_approval_cards(approval_id,tenant_id,approver_open_id,message_id) VALUES(?,?,?,?) ON CONFLICT DO NOTHING", (approval["id"], approval["tenant_id"], approval["open_id"], payload["data"]["message_id"]))
                db.commit()
                sent += 1
        return sent
    finally:
        db.close()

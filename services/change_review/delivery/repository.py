"""交付授权持久化：全部 SQL 集中在此。"""
from __future__ import annotations

import json
import uuid
from datetime import UTC
from typing import Any


def stamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def authorization_row(row) -> dict[str, Any]:
    raw = row["waived_blockers"]
    if isinstance(raw, str):
        try:
            waived = json.loads(raw)
        except json.JSONDecodeError:
            waived = []
    else:
        waived = raw or []
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "digestId": str(row["digest_id"]),
        "decisionRunId": str(row["decision_run_id"]) if row["decision_run_id"] else None,
        "action": row["action"],
        "gateFingerprint": row["gate_fingerprint"],
        "waivedBlockers": [str(item) for item in waived],
        "reason": row["reason"] or "",
        "actorUserId": str(row["actor_user_id"]),
        "requestId": row["request_id"],
        "requestHash": row["request_hash"],
        "createdAt": stamp(row["created_at"]),
    }


def find_by_hash(db, tenant_id: str, request_hash: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_authorizations "
        "WHERE tenant_id=? AND request_hash=?",
        (tenant_id, request_hash),
    ).fetchone()


def insert_authorization(
    db,
    *,
    tenant_id: str,
    session_id: str,
    digest_id: str,
    decision_run_id: str | None,
    action: str,
    gate_fingerprint: str,
    gate_snapshot: dict[str, Any],
    waived_blockers: list[str],
    reason: str,
    actor_user_id: str,
    request_id: str | None,
    request_hash: str,
):
    return db.execute(
        "INSERT INTO change_review_delivery_authorizations("
        "id,tenant_id,session_id,digest_id,decision_run_id,action,gate_fingerprint,"
        "gate_snapshot,waived_blockers,reason,actor_user_id,request_id,request_hash"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
        (
            str(uuid.uuid4()),
            tenant_id,
            session_id,
            digest_id,
            decision_run_id,
            action,
            gate_fingerprint,
            json.dumps(gate_snapshot, ensure_ascii=False),
            json.dumps(waived_blockers, ensure_ascii=False),
            reason[:2000],
            actor_user_id,
            (request_id or "")[:128] or None,
            request_hash,
        ),
    ).fetchone()


def latest_authorization(db, tenant_id: str, session_id: str):
    return db.execute(
        "SELECT * FROM change_review_delivery_authorizations "
        "WHERE tenant_id=? AND session_id=? ORDER BY created_at DESC, id DESC LIMIT 1",
        (tenant_id, session_id),
    ).fetchone()


def list_authorizations(
    db, tenant_id: str, session_id: str, limit: int = 50
) -> list[dict[str, Any]]:
    """最新授权在前；LIMIT 截断时保留最近的记录，而不是最旧的。"""
    rows = db.execute(
        "SELECT * FROM change_review_delivery_authorizations "
        "WHERE tenant_id=? AND session_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
        (tenant_id, session_id, max(1, min(200, limit))),
    ).fetchall()
    return [authorization_row(row) for row in rows]

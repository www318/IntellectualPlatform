"""人工裁决提交的幂等重放。

- 同 (tenant, user, key) + 同 request_hash -> 返回原响应；
- 同 key 不同请求体 -> 409，避免「网络重试」变成两次裁决。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from services.api.database import is_integrity_error
from services.change_review.human_review.exceptions import IdempotencyConflict


def request_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def lookup(db, tenant_id: str, user_id: str, key: str):
    return db.execute(
        "SELECT status_code, request_hash, response FROM change_review_review_idempotency "
        "WHERE tenant_id=? AND user_id=? AND idempotency_key=?",
        (tenant_id, user_id, key),
    ).fetchone()


def store(
    db,
    *,
    tenant_id: str,
    user_id: str,
    key: str,
    digest: str,
    status_code: int,
    response: dict[str, Any],
) -> None:
    try:
        db.execute(
            "INSERT INTO change_review_review_idempotency("
            "id,tenant_id,user_id,idempotency_key,request_hash,status_code,response) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()),
                tenant_id,
                user_id,
                key[:128],
                digest,
                status_code,
                json.dumps(response, ensure_ascii=False),
            ),
        )
    except Exception as error:  # noqa: BLE001 - 并发同 key 统一按冲突处理
        if not is_integrity_error(error):
            raise
        # 并发输家：不覆盖赢家的记录，由上层重新读取后判定。
        raise IdempotencyConflict("同一 Idempotency-Key 正在被处理，请重试") from None


def decode(row) -> dict[str, Any]:
    response = row["response"]
    if isinstance(response, str):
        return json.loads(response)
    return dict(response or {})

"""人工冲突裁决（Conflict Resolution Workspace 的写入闭环）。

与 Human Review 的边界：
- Human Review 审核的是**一条** Decision（accept/reject/要求修订）；
- 冲突裁决处理的是**多个 Reviewer / Decision 之间**的冲突，产物是冲突组的新状态。

硬约束：
- 只追加 ``change_review_conflict_arbitrations``，绝不改写 Reviewer 的
  PROPOSED 行，也不改写确定性 Resolver 已写入的裁决历史；
- 冲突组状态用 ``version`` 乐观锁推进，版本过期返回 409 并附带最新版本；
- 同一请求（request_hash）重复提交复用既有裁决行，不产生第二条；
- 已 ``resolved`` 的冲突组必须先显式 REOPEN 才能再次裁决，重新打开本身留痕。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC
from typing import Any

from services.api.database import is_integrity_error

#: 人工裁决动作。KEEP_* / REJECT_ALL 终结冲突，ESCALATE 交回人工队列，
#: REOPEN 把已终结的冲突组重新打开。
ARBITRATION_ACTIONS = (
    "KEEP_MEMBER",
    "KEEP_ALL",
    "REJECT_ALL",
    "ESCALATE",
    "REOPEN",
)

#: 冲突组状态。open = 待裁决，resolved = 已终结，escalated = 已升级待人工。
GROUP_STATUS_OPEN = "open"
GROUP_STATUS_RESOLVED = "resolved"
GROUP_STATUS_ESCALATED = "escalated"

#: 动作 -> 裁决后的冲突组状态。
ACTION_TO_STATUS = {
    "KEEP_MEMBER": GROUP_STATUS_RESOLVED,
    "KEEP_ALL": GROUP_STATUS_RESOLVED,
    "REJECT_ALL": GROUP_STATUS_RESOLVED,
    "ESCALATE": GROUP_STATUS_ESCALATED,
    "REOPEN": GROUP_STATUS_OPEN,
}

MAX_RATIONALE = 2000


class ConflictArbitrationError(Exception):
    """冲突裁决错误，映射到稳定 HTTP 语义。"""

    status_code = 400

    def __init__(self, message: str, *, latest: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.latest = latest


class ConflictNotFound(ConflictArbitrationError):
    status_code = 404


class ArbitrationVersionConflict(ConflictArbitrationError):
    status_code = 409


class InvalidArbitration(ConflictArbitrationError):
    status_code = 400


class ArbitrationNotAllowed(ConflictArbitrationError):
    status_code = 422


def _stamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _request_hash(
    *,
    conflict_id: str,
    actor_user_id: str,
    action: str,
    canonical_finding_id: str | None,
    rationale: str,
    expected_version: int,
) -> str:
    payload = {
        "conflictId": conflict_id,
        "actorUserId": actor_user_id,
        "action": action,
        "canonicalFindingId": canonical_finding_id or "",
        "rationale": rationale,
        "expectedVersion": int(expected_version),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _group_row(db, tenant_id: str, session_id: str, conflict_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT * FROM change_review_conflict_groups "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (tenant_id, session_id, conflict_id),
    ).fetchone()
    if row is None:
        raise ConflictNotFound("冲突组不存在或不属于该会话")
    return dict(row)


def group_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "conflictType": row["conflict_type"],
        "status": row["status"],
        "resolution": row["resolution"] or "",
        "resolutionReason": row["resolution_reason"] or "",
        "canonicalFindingId": str(row["canonical_finding_id"])
        if row["canonical_finding_id"]
        else None,
        "version": int(row["version"] or 1),
        "createdAt": _stamp(row.get("created_at")),
        "resolvedAt": _stamp(row.get("resolved_at")) or None,
    }


def _arbitration_row(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "conflictGroupId": str(row["conflict_group_id"]),
        "action": row["action"],
        "status": row["status"],
        "canonicalFindingId": str(row["canonical_finding_id"])
        if row["canonical_finding_id"]
        else None,
        "rationale": row["rationale"] or "",
        "previousVersion": int(row["previous_version"]),
        "newVersion": int(row["new_version"]),
        "actorUserId": str(row["actor_user_id"]),
        "requestId": row["request_id"],
        "requestHash": row["request_hash"],
        "createdAt": _stamp(row["created_at"]),
    }


def list_arbitrations(
    db,
    *,
    tenant_id: str,
    session_id: str,
    conflict_id: str,
) -> list[dict[str, Any]]:
    """冲突裁决历史（追加式，按时间升序）。"""
    _group_row(db, tenant_id, session_id, conflict_id)
    rows = db.execute(
        "SELECT * FROM change_review_conflict_arbitrations "
        "WHERE tenant_id=? AND session_id=? AND conflict_group_id=? "
        "ORDER BY created_at, id",
        (tenant_id, session_id, conflict_id),
    ).fetchall()
    return [_arbitration_row(row) for row in rows]


def arbitrate(
    db,
    *,
    tenant_id: str,
    session_id: str,
    conflict_id: str,
    actor_user_id: str,
    action: str,
    rationale: str,
    expected_version: int,
    canonical_finding_id: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """对冲突组追加一条人工裁决并推进其状态。"""
    if action not in ARBITRATION_ACTIONS:
        raise InvalidArbitration(f"非法裁决动作：{action}")
    text = (rationale or "").strip()
    if not text:
        raise InvalidArbitration("裁决理由不能为空")
    if len(text) > MAX_RATIONALE:
        raise InvalidArbitration(f"裁决理由不能超过 {MAX_RATIONALE} 字符")
    if not actor_user_id:
        raise InvalidArbitration("缺少操作人身份")

    request_hash = _request_hash(
        conflict_id=conflict_id,
        actor_user_id=actor_user_id,
        action=action,
        canonical_finding_id=canonical_finding_id,
        rationale=text,
        expected_version=expected_version,
    )
    existing = db.execute(
        "SELECT * FROM change_review_conflict_arbitrations "
        "WHERE tenant_id=? AND request_hash=?",
        (tenant_id, request_hash),
    ).fetchone()
    if existing is not None:
        return {**_arbitration_row(existing), "reused": True}

    group = _group_row(db, tenant_id, session_id, conflict_id)
    current_status = str(group["status"] or GROUP_STATUS_OPEN)
    if current_status == GROUP_STATUS_RESOLVED and action != "REOPEN":
        raise ArbitrationNotAllowed(
            "冲突组已终结；需要重新裁决请先执行 REOPEN"
        )
    if current_status != GROUP_STATUS_RESOLVED and action == "REOPEN":
        raise ArbitrationNotAllowed("只有已终结的冲突组才能重新打开")

    if action == "KEEP_MEMBER":
        member = db.execute(
            "SELECT 1 FROM change_review_conflict_members "
            "WHERE tenant_id=? AND conflict_group_id=? AND finding_id=?",
            (tenant_id, conflict_id, canonical_finding_id or ""),
        ).fetchone()
        if member is None:
            raise InvalidArbitration("KEEP_MEMBER 必须指定该冲突组的成员 Finding")
    elif canonical_finding_id:
        raise InvalidArbitration(f"{action} 不接受 canonicalFindingId")

    new_status = ACTION_TO_STATUS[action]
    previous_version = int(group["version"] or 1)
    updated = db.execute(
        "UPDATE change_review_conflict_groups SET status=?, resolution=?, "
        "resolution_reason=?, canonical_finding_id=?, version=version+1, "
        "resolved_at=CASE WHEN ?='resolved' THEN now() ELSE NULL END "
        "WHERE tenant_id=? AND session_id=? AND id=? AND version=? RETURNING *",
        (
            new_status,
            action,
            text,
            canonical_finding_id if action == "KEEP_MEMBER" else None,
            new_status,
            tenant_id,
            session_id,
            conflict_id,
            int(expected_version),
        ),
    ).fetchone()
    if updated is None:
        db.rollback()
        latest = _group_row(db, tenant_id, session_id, conflict_id)
        raise ArbitrationVersionConflict(
            "冲突组版本已变化，请重新读取后再裁决", latest=group_snapshot(latest)
        )

    arbitration_id = str(uuid.uuid4())
    try:
        db.execute("SAVEPOINT conflict_arbitration_insert")
        row = db.execute(
            "INSERT INTO change_review_conflict_arbitrations("
            "id,tenant_id,session_id,conflict_group_id,action,status,"
            "canonical_finding_id,rationale,previous_version,new_version,"
            "actor_user_id,request_id,request_hash"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
            (
                arbitration_id,
                tenant_id,
                session_id,
                conflict_id,
                action,
                new_status,
                canonical_finding_id if action == "KEEP_MEMBER" else None,
                text,
                previous_version,
                previous_version + 1,
                actor_user_id,
                (request_id or "")[:128] or None,
                request_hash,
            ),
        ).fetchone()
        db.execute("RELEASE SAVEPOINT conflict_arbitration_insert")
    except Exception as error:  # noqa: BLE001 - 并发同 hash 插入统一转复用
        db.execute("ROLLBACK TO SAVEPOINT conflict_arbitration_insert")
        if is_integrity_error(error):
            raced = db.execute(
                "SELECT * FROM change_review_conflict_arbitrations "
                "WHERE tenant_id=? AND request_hash=?",
                (tenant_id, request_hash),
            ).fetchone()
            if raced is not None:
                db.rollback()
                return {**_arbitration_row(raced), "reused": True}
        raise
    return {**_arbitration_row(row), "reused": False, "group": group_snapshot(dict(updated))}

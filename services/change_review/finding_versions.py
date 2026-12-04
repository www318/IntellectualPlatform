"""Finding 版本历史与乐观锁。

原始 Agent 输出只在版本 1 写入；后续任何修改（Reviewer、人工裁决、规则修正）
都追加新版本并更新当前记录。版本写入用 `SELECT ... FOR UPDATE` 在事务内串行化，
同时用 expected_version 提供乐观锁语义。
"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable

from services.change_review.schemas import VersionConflictError

ALLOWED_FIELDS = {
    "category",
    "severity",
    "title",
    "description",
    "file_path",
    "start_line",
    "end_line",
    "quote",
    "confidence",
    "verification_status",
    "reasoning",
    "recommendation",
    "status",
    "canonical_finding_id",
    "reviewer_decision",
    "evidence",
    "raw_payload",
}


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith(("{", "[")):
            try:
                return _jsonable(json.loads(stripped))
            except json.JSONDecodeError:
                return value
        return value
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def finding_snapshot(row: Any) -> dict[str, Any]:
    """把数据库行转成可存 JSONB 的完整快照。"""
    data = dict(row) if not isinstance(row, dict) else row
    return {key: _jsonable(value) for key, value in data.items()}


def _load(db, tenant_id: str, finding_id: str, *, lock: bool = False):
    sql = "SELECT * FROM change_review_findings WHERE tenant_id=? AND id=?"
    if lock:
        sql += " FOR UPDATE"
    return db.execute(sql, (tenant_id, finding_id)).fetchone()


def record_initial_version(
    db,
    tenant_id: str,
    finding_id: str,
    *,
    created_by: str | None = None,
    reason: str = "initial agent finding",
) -> dict[str, Any]:
    row = _load(db, tenant_id, finding_id)
    if not row:
        raise KeyError("Finding 不存在")
    snapshot = finding_snapshot(row)
    db.execute(
        "INSERT INTO change_review_finding_versions("
        "id,tenant_id,finding_id,version,snapshot,reason,created_by"
        ") VALUES(?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()), tenant_id, finding_id, int(row["version"] or 1),
            snapshot, reason, created_by,
        ),
    )
    return snapshot


def append_version(
    db,
    tenant_id: str,
    finding_id: str,
    *,
    changes: dict[str, Any],
    expected_version: int | None = None,
    created_by: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """追加一个版本并返回新快照；不做原地覆盖。"""
    unknown = set(changes) - ALLOWED_FIELDS
    if unknown:
        raise ValueError(f"不允许修改字段：{sorted(unknown)}")

    row = _load(db, tenant_id, finding_id, lock=True)
    if not row:
        raise KeyError("Finding 不存在")
    current = int(row["version"] or 1)
    if expected_version is not None and current != expected_version:
        raise VersionConflictError(f"Finding 版本冲突：期望 {expected_version}，实际 {current}")

    next_version = current + 1
    snapshot = finding_snapshot(row)
    snapshot.update({key: _jsonable(value) for key, value in changes.items()})
    snapshot["version"] = next_version

    db.execute(
        "INSERT INTO change_review_finding_versions("
        "id,tenant_id,finding_id,version,snapshot,reason,created_by"
        ") VALUES(?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()), tenant_id, finding_id, next_version,
            snapshot, reason[:1000], created_by,
        ),
    )
    if changes:
        columns = ", ".join(f"{field}=?" for field in changes)
        values = [_jsonable(changes[field]) for field in changes]
        db.execute(
            f"UPDATE change_review_findings SET {columns}, version=?, updated_at=now() "
            "WHERE tenant_id=? AND id=?",
            (*values, next_version, tenant_id, finding_id),
        )
    else:
        db.execute(
            "UPDATE change_review_findings SET version=?, updated_at=now() "
            "WHERE tenant_id=? AND id=?",
            (next_version, tenant_id, finding_id),
        )
    return snapshot


def list_versions(db, tenant_id: str, finding_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT id,version,snapshot,reason,created_by,created_at "
        "FROM change_review_finding_versions "
        "WHERE tenant_id=? AND finding_id=? ORDER BY version",
        (tenant_id, finding_id),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "version": int(row["version"]),
            "snapshot": finding_snapshot(
                json.loads(row["snapshot"]) if isinstance(row["snapshot"], str) else row["snapshot"]
            ),
            "reason": row["reason"],
            "createdBy": str(row["created_by"]) if row["created_by"] else None,
            "createdAt": row["created_at"].isoformat() if row["created_at"] else "",
        }
        for row in rows
    ]


def current_version(db, tenant_id: str, finding_id: str) -> int | None:
    row = _load(db, tenant_id, finding_id)
    return int(row["version"]) if row else None

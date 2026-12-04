"""冲突裁决持久化（B3-04-05）：追加式，绝不改写历史。

对应 V111 两张表：
- ``change_review_conflict_resolutions``        一组冲突一行裁决；
- ``change_review_conflict_resolution_members``  成员逐条建议。

幂等语义（对齐 B3-03 风格）：
- 同 ``request_hash`` 重复执行 -> 复用既有裁决行（唯一索引 + 重读）；
- 同组不同输入 -> 新 hash 追加新行，旧行保留；
- 并发插入同 hash -> 输家捕获唯一冲突后重读复用，不报错给调用方。

**绝不触碰** B3-03 的 PROPOSED 行（change_review_decisions）。
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from services.api.database import is_integrity_error
from services.change_review.conflict_resolution.models import (
    RESOLVER_VERSION,
    ConflictCase,
    ResolutionOutcome,
    resolution_request_hash,
)


def _stamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def find_resolution_by_hash(
    db,
    tenant_id: str,
    request_hash: str,
) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM change_review_conflict_resolutions "
        "WHERE tenant_id=? AND request_hash=?",
        (tenant_id, request_hash),
    ).fetchone()
    return _resolution_from_row(row) if row else None


def _resolution_from_row(row) -> dict[str, Any]:
    evidence = row["evidence_snapshot"]
    if isinstance(evidence, str) and evidence:
        import json

        try:
            evidence = json.loads(evidence)
        except json.JSONDecodeError:
            evidence = []
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "decisionRunId": str(row["decision_run_id"]),
        "conflictGroupId": str(row["conflict_group_id"]),
        "conflictType": row["conflict_type"],
        "resolution": row["resolution"],
        "status": row["status"],
        "canonicalFindingId": str(row["canonical_finding_id"])
        if row["canonical_finding_id"]
        else None,
        "rationale": row["rationale"] or "",
        "evidenceSnapshot": evidence if isinstance(evidence, list) else [],
        "resolverVersion": row["resolver_version"],
        "requestHash": row["request_hash"],
        "createdAt": _stamp(row["created_at"]),
    }


def persist_resolution(
    db,
    case: ConflictCase,
    outcome: ResolutionOutcome,
    *,
    tenant_id: str,
    resolver_version: str = RESOLVER_VERSION,
) -> dict[str, Any]:
    """追加一条裁决（含成员建议）；同输入幂等复用。

    返回裁决行摘要（含 members）。
    """
    request_hash = resolution_request_hash(case, resolver_version=resolver_version)
    existing = find_resolution_by_hash(db, tenant_id, request_hash)
    if existing is not None:
        existing["members"] = load_resolution_members(db, tenant_id, existing["id"])
        existing["reused"] = True
        return existing

    resolution_id = str(uuid.uuid4())
    try:
        db.execute("SAVEPOINT conflict_resolution_insert")
        db.execute(
            "INSERT INTO change_review_conflict_resolutions("
            "id,tenant_id,session_id,decision_run_id,conflict_group_id,"
            "conflict_type,resolution,status,canonical_finding_id,rationale,"
            "evidence_snapshot,resolver_version,request_hash"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                resolution_id,
                tenant_id,
                case.session_id,
                case.decision_run_id,
                case.conflict_group_id,
                outcome.conflict_type,
                outcome.resolution,
                outcome.status,
                outcome.canonical_finding_id,
                outcome.rationale[:4000],
                outcome.evidence_snapshot,
                resolver_version,
                request_hash,
            ),
        )
        for member in outcome.members:
            db.execute(
                "INSERT INTO change_review_conflict_resolution_members("
                "id,tenant_id,resolution_id,finding_id,suggested_verdict,"
                "suggested_severity,reason"
                ") VALUES(?,?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()),
                    tenant_id,
                    resolution_id,
                    member.finding_id,
                    member.suggested_verdict,
                    member.suggested_severity,
                    member.reason[:2000],
                ),
            )
        db.execute("RELEASE SAVEPOINT conflict_resolution_insert")
    except Exception as error:  # noqa: BLE001 - 并发同 hash 插入统一转复用
        db.execute("ROLLBACK TO SAVEPOINT conflict_resolution_insert")
        if is_integrity_error(error):
            raced = find_resolution_by_hash(db, tenant_id, request_hash)
            if raced is not None:
                raced["members"] = load_resolution_members(db, tenant_id, raced["id"])
                raced["reused"] = True
                return raced
        raise

    return {
        "id": resolution_id,
        "sessionId": case.session_id,
        "decisionRunId": case.decision_run_id,
        "conflictGroupId": case.conflict_group_id,
        "conflictType": outcome.conflict_type,
        "resolution": outcome.resolution,
        "status": outcome.status,
        "canonicalFindingId": outcome.canonical_finding_id,
        "rationale": outcome.rationale,
        "evidenceSnapshot": list(outcome.evidence_snapshot),
        "resolverVersion": resolver_version,
        "requestHash": request_hash,
        "createdAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "members": [item.as_dict() for item in outcome.members],
        "reused": False,
    }


def load_resolution_members(
    db,
    tenant_id: str,
    resolution_id: str,
) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_conflict_resolution_members "
        "WHERE tenant_id=? AND resolution_id=? ORDER BY finding_id",
        (tenant_id, resolution_id),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "findingId": str(row["finding_id"]),
            "suggestedVerdict": row["suggested_verdict"],
            "suggestedSeverity": row["suggested_severity"],
            "reason": row["reason"] or "",
        }
        for row in rows
    ]


def load_resolutions(
    db,
    tenant_id: str,
    decision_run_id: str,
) -> list[dict[str, Any]]:
    """读取某 Decision Run 的全部冲突裁决（按创建时间升序 = 追加历史）。"""
    rows = db.execute(
        "SELECT * FROM change_review_conflict_resolutions "
        "WHERE tenant_id=? AND decision_run_id=? ORDER BY created_at, id",
        (tenant_id, decision_run_id),
    ).fetchall()
    result = []
    for row in rows:
        item = _resolution_from_row(row)
        item["members"] = load_resolution_members(db, tenant_id, item["id"])
        result.append(item)
    return result

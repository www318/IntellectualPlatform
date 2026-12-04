"""冲突组的持久化与读取。"""
from __future__ import annotations

import json
import uuid
from typing import Any

from services.change_review.conflict.models import ConflictGroup


def persist_groups(
    db,
    tenant_id: str,
    session_id: str,
    groups: list[ConflictGroup],
) -> list[str]:
    group_ids: list[str] = []
    for group in groups:
        group_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO change_review_conflict_groups("
            "id,tenant_id,session_id,conflict_type,canonical_finding_id,status,"
            "resolution,resolution_reason,resolved_at"
            ") VALUES(?,?,?,?,?,?,?,?,?)",
            (
                group_id,
                tenant_id,
                session_id,
                group.conflict_type,
                group.canonical_finding_id,
                group.status,
                group.resolution,
                group.resolution_reason,
                None,
            ),
        )
        for member in group.members:
            db.execute(
                "INSERT INTO change_review_conflict_members("
                "id,tenant_id,conflict_group_id,finding_id,role"
                ") VALUES(?,?,?,?,?)",
                (str(uuid.uuid4()), tenant_id, group_id, member.finding_id, member.role),
            )
        group_ids.append(group_id)
    return group_ids


def load_groups(db, tenant_id: str, session_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_conflict_groups "
        "WHERE tenant_id=? AND session_id=? ORDER BY conflict_type, created_at",
        (tenant_id, session_id),
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        members = db.execute(
            "SELECT finding_id,role FROM change_review_conflict_members "
            "WHERE tenant_id=? AND conflict_group_id=? ORDER BY role, finding_id",
            (tenant_id, row["id"]),
        ).fetchall()
        result.append(
            {
                "id": str(row["id"]),
                "conflictType": row["conflict_type"],
                "canonicalFindingId": str(row["canonical_finding_id"])
                if row["canonical_finding_id"]
                else None,
                "status": row["status"],
                "resolution": row["resolution"],
                "resolutionReason": row["resolution_reason"],
                # 人工裁决用乐观锁推进状态；UI 必须拿到当前版本才能提交裁决。
                "version": int(row["version"] or 1),
                "createdAt": row["created_at"].isoformat() if row["created_at"] else "",
                "members": [
                    {"findingId": str(member["finding_id"]), "role": member["role"]}
                    for member in members
                ],
            }
        )
    return result

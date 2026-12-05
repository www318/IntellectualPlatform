"""Human Review 持久化：全部 SQL 集中在此，服务层不直接拼语句。"""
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


def assignment_row(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "decisionId": str(row["decision_id"]),
        "status": row["status"],
        "assignedUserId": str(row["assigned_user_id"]) if row["assigned_user_id"] else None,
        "version": int(row["version"]),
        "createdBy": str(row["created_by"]),
        "createdAt": stamp(row["created_at"]),
        "updatedAt": stamp(row["updated_at"]),
    }


def human_decision_row(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "decisionId": str(row["decision_id"]),
        "assignmentId": str(row["assignment_id"]) if row["assignment_id"] else None,
        "resolutionId": str(row["resolution_id"]) if row["resolution_id"] else None,
        "actorUserId": str(row["actor_user_id"]),
        "verdict": row["verdict"],
        "reason": row["reason"] or "",
        "sequence": int(row["sequence"] or 0),
        "createdAt": stamp(row["created_at"]),
    }


def decision_in_session(db, tenant_id: str, session_id: str, decision_id: str):
    return db.execute(
        "SELECT d.* FROM change_review_decisions d "
        "JOIN change_review_decision_runs r "
        "  ON r.tenant_id=d.tenant_id AND r.id=d.decision_run_id "
        "WHERE d.tenant_id=? AND d.session_id=? AND d.id=? AND r.session_id=?",
        (tenant_id, session_id, decision_id, session_id),
    ).fetchone()


def create_assignment(
    db,
    *,
    tenant_id: str,
    session_id: str,
    decision_id: str,
    created_by: str,
    assigned_user_id: str | None,
) -> dict[str, Any]:
    row = db.execute(
        "INSERT INTO change_review_review_assignments("
        "id,tenant_id,session_id,decision_id,status,assigned_user_id,version,created_by) "
        "VALUES(?,?,?,?,'PENDING',?,1,?) RETURNING *",
        (str(uuid.uuid4()), tenant_id, session_id, decision_id, assigned_user_id, created_by),
    ).fetchone()
    return assignment_row(row)


def load_assignment(db, tenant_id: str, session_id: str, assignment_id: str):
    return db.execute(
        "SELECT * FROM change_review_review_assignments "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (tenant_id, session_id, assignment_id),
    ).fetchone()


def list_assignments(
    db,
    tenant_id: str,
    session_id: str,
    *,
    status: str | None = None,
    decision_id: str | None = None,
    assigned_user_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    sql = (
        "SELECT a.*, (SELECT d.decision FROM change_review_decisions d "
        "  WHERE d.tenant_id=a.tenant_id AND d.id=a.decision_id) AS decision_verdict, "
        "(SELECT f.title FROM change_review_decisions d "
        "  JOIN change_review_findings f ON f.tenant_id=d.tenant_id AND f.id=d.finding_id "
        "  WHERE d.tenant_id=a.tenant_id AND d.id=a.decision_id) AS finding_title, "
        "(SELECT d.stage FROM change_review_decisions d "
        "  WHERE d.tenant_id=a.tenant_id AND d.id=a.decision_id) AS decision_stage "
        "FROM change_review_review_assignments a "
        "WHERE a.tenant_id=? AND a.session_id=?"
    )
    params: list[Any] = [tenant_id, session_id]
    if status:
        sql += " AND a.status=?"
        params.append(status)
    if decision_id:
        sql += " AND a.decision_id=?"
        params.append(decision_id)
    if assigned_user_id:
        sql += " AND a.assigned_user_id=?"
        params.append(assigned_user_id)
    sql += " ORDER BY a.created_at DESC, a.id LIMIT ? OFFSET ?"
    params.extend([max(1, min(200, limit)), max(0, offset)])
    items = []
    for row in db.execute(sql, tuple(params)).fetchall():
        item = assignment_row(row)
        item["decisionVerdict"] = row["decision_verdict"]
        item["decisionStage"] = row["decision_stage"]
        item["findingTitle"] = row["finding_title"] or ""
        item["latestHumanDecision"] = None
        items.append(item)
    if not items:
        return items
    # 批量取每个任务最新一条人工裁决，避免逐行查询。
    assignment_ids = [item["id"] for item in items]
    placeholders = ",".join("?" for _ in assignment_ids)
    latest = db.execute(
        "SELECT DISTINCT ON (assignment_id) * FROM change_review_human_decisions "
        f"WHERE tenant_id=? AND assignment_id IN ({placeholders}) "
        "ORDER BY assignment_id, sequence DESC",
        (tenant_id, *assignment_ids),
    ).fetchall()
    by_assignment = {str(row["assignment_id"]): human_decision_row(row) for row in latest}
    for item in items:
        item["latestHumanDecision"] = by_assignment.get(item["id"])
    return items


def update_assignment_versioned(
    db,
    *,
    tenant_id: str,
    session_id: str,
    assignment_id: str,
    expected_version: int,
    new_status: str,
    actor_user_id: str,
    from_statuses: tuple[str, ...],
):
    placeholders = ",".join("?" for _ in from_statuses)
    return db.execute(
        "UPDATE change_review_review_assignments SET "
        "status=?, version=version+1, updated_at=now(), "
        "assigned_user_id=COALESCE(assigned_user_id, ?) "
        "WHERE tenant_id=? AND session_id=? AND id=? AND version=? "
        f"AND status IN ({placeholders}) RETURNING *",
        (
            new_status,
            actor_user_id,
            tenant_id,
            session_id,
            assignment_id,
            expected_version,
            *from_statuses,
        ),
    ).fetchone()


def insert_human_decision(
    db,
    *,
    tenant_id: str,
    assignment_id: str,
    decision_id: str,
    actor_user_id: str,
    verdict: str,
    reason: str,
    expected_version: int,
    request_id: str | None,
    previous_decision: str,
) -> dict[str, Any]:
    row = db.execute(
        "INSERT INTO change_review_human_decisions("
        "id,tenant_id,decision_id,assignment_id,actor_user_id,action,previous_decision,"
        "new_decision,reason,verdict,expected_version,request_id) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
        (
            str(uuid.uuid4()),
            tenant_id,
            decision_id,
            assignment_id,
            actor_user_id,
            verdict,
            previous_decision,
            verdict,
            reason[:2000],
            verdict,
            expected_version,
            (request_id or "")[:128] or None,
        ),
    ).fetchone()
    return human_decision_row(row)


def latest_human_decision(db, tenant_id: str, assignment_id: str):
    row = db.execute(
        "SELECT * FROM change_review_human_decisions "
        "WHERE tenant_id=? AND assignment_id=? ORDER BY sequence DESC LIMIT 1",
        (tenant_id, assignment_id),
    ).fetchone()
    return human_decision_row(row) if row else None


def list_human_decisions(db, tenant_id: str, assignment_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_human_decisions "
        "WHERE tenant_id=? AND assignment_id=? ORDER BY sequence",
        (tenant_id, assignment_id),
    ).fetchall()
    return [human_decision_row(row) for row in rows]


def insert_history(
    db,
    *,
    tenant_id: str,
    assignment_id: str,
    human_decision_id: str,
    previous_version: int | None,
    new_version: int,
    previous_verdict: str | None,
    new_verdict: str,
    changed_by: str,
    change_reason: str,
) -> None:
    db.execute(
        "INSERT INTO change_review_human_decision_history("
        "id,tenant_id,assignment_id,human_decision_id,previous_version,new_version,"
        "previous_verdict,new_verdict,changed_by,change_reason) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (tenant_id, assignment_id, new_version) DO NOTHING",
        (
            str(uuid.uuid4()),
            tenant_id,
            assignment_id,
            human_decision_id,
            previous_version,
            new_version,
            previous_verdict,
            new_verdict,
            changed_by,
            change_reason[:2000],
        ),
    )


def list_history(db, tenant_id: str, assignment_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_human_decision_history "
        "WHERE tenant_id=? AND assignment_id=? ORDER BY new_version",
        (tenant_id, assignment_id),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "humanDecisionId": str(row["human_decision_id"]),
            "previousVersion": row["previous_version"],
            "newVersion": int(row["new_version"]),
            "previousVerdict": row["previous_verdict"],
            "newVerdict": row["new_verdict"],
            "changedBy": str(row["changed_by"]),
            "changeReason": row["change_reason"] or "",
            "changedAt": stamp(row["changed_at"]),
        }
        for row in rows
    ]


def insert_audit(
    db,
    *,
    tenant_id: str,
    assignment_id: str | None,
    human_decision_id: str | None,
    actor_user_id: str,
    action: str,
    previous_status: str | None,
    new_status: str | None,
    version: int | None,
    request_id: str | None,
    detail: dict[str, Any] | None = None,
) -> None:
    db.execute(
        "INSERT INTO change_review_review_audit("
        "id,tenant_id,assignment_id,human_decision_id,actor_user_id,action,"
        "previous_status,new_status,version,request_id,detail) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()),
            tenant_id,
            assignment_id,
            human_decision_id,
            actor_user_id,
            action,
            previous_status,
            new_status,
            version,
            (request_id or "")[:128] or None,
            json.dumps(detail or {}, ensure_ascii=False),
        ),
    )


def list_audit(db, tenant_id: str, assignment_id: str, limit: int = 100) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_review_audit "
        "WHERE tenant_id=? AND assignment_id=? ORDER BY created_at, id LIMIT ?",
        (tenant_id, assignment_id, max(1, min(500, limit))),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "actorUserId": str(row["actor_user_id"]),
            "action": row["action"],
            "previousStatus": row["previous_status"],
            "newStatus": row["new_status"],
            "version": row["version"],
            "requestId": row["request_id"],
            "detail": row["detail"] if not isinstance(row["detail"], str) else json.loads(row["detail"]),
            "createdAt": stamp(row["created_at"]),
        }
        for row in rows
    ]

"""Reviewer 决策的持久化与查询。

所有写入都在调用方事务内执行（不自行 commit），由上层决定何时落盘或回滚。
跨租户、跨 Session 引用在此处被拒绝；历史 Decision 只追加、不覆盖。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from services.api.database import is_integrity_error
from services.change_review.reviewer.models import (
    HUMAN_ACTIONS,
    DecisionType,
    HumanDecision,
    ReviewerDecision,
    ReviewerDecisionRun,
    ReviewerEvidence,
)


def _stamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def logical_execution_id(input_fingerprint: str, configuration_hash: str) -> str:
    return hashlib.sha256(
        f"{input_fingerprint}\u0000{configuration_hash}".encode("utf-8")
    ).hexdigest()


def _run_from_row(row) -> ReviewerDecisionRun:
    return ReviewerDecisionRun(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        session_id=str(row["session_id"]),
        reviewer_agent_version_id=str(row["reviewer_agent_version_id"])
        if row["reviewer_agent_version_id"]
        else None,
        execution_run_id=str(row["execution_run_id"]) if row["execution_run_id"] else None,
        logical_execution_id=row["logical_execution_id"],
        input_fingerprint=row["input_fingerprint"],
        configuration_hash=row["configuration_hash"],
        status=row["status"],
        total_findings=int(row["total_findings"] or 0),
        confirmed_count=int(row["confirmed_count"] or 0),
        rejected_count=int(row["rejected_count"] or 0),
        needs_human_count=int(row["needs_human_count"] or 0),
        started_at=_stamp(row["started_at"]),
        completed_at=_stamp(row["completed_at"]),
        created_at=_stamp(row["created_at"]),
    )


def _find_existing_run(db, tenant_id: str, logical_id: str) -> ReviewerDecisionRun | None:
    row = db.execute(
        "SELECT * FROM change_review_decision_runs "
        "WHERE tenant_id=? AND logical_execution_id=? AND status NOT IN ('FAILED','CANCELLED') "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, logical_id),
    ).fetchone()
    return _run_from_row(row) if row else None


def create_decision_run(
    db,
    *,
    tenant_id: str,
    session_id: str,
    input_fingerprint: str,
    configuration_hash: str,
    reviewer_agent_version_id: str | None = None,
    execution_run_id: str | None = None,
    status: str = "QUEUED",
) -> tuple[ReviewerDecisionRun, bool]:
    """创建（或复用）一次 Reviewer 执行。

    返回 ``(run, created)``；``created=False`` 表示命中幂等，复用了已有 Run。
    幂等由数据库部分唯一索引保证，Python 层的先查后插只是快路径。
    """
    logical_id = logical_execution_id(input_fingerprint, configuration_hash)
    existing = _find_existing_run(db, tenant_id, logical_id)
    if existing:
        return existing, False

    run_id = str(uuid.uuid4())
    db.execute("SAVEPOINT decision_run_insert")
    try:
        row = db.execute(
            "INSERT INTO change_review_decision_runs("
            "id,tenant_id,session_id,reviewer_agent_version_id,execution_run_id,"
            "logical_execution_id,input_fingerprint,configuration_hash,status,started_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?) RETURNING *",
            (
                run_id,
                tenant_id,
                session_id,
                reviewer_agent_version_id,
                execution_run_id,
                logical_id,
                input_fingerprint,
                configuration_hash,
                status,
                datetime.now(UTC),
            ),
        ).fetchone()
        db.execute("RELEASE SAVEPOINT decision_run_insert")
        return _run_from_row(row), True
    except Exception as error:  # noqa: BLE001 - 并发重复时退回复用
        db.execute("ROLLBACK TO SAVEPOINT decision_run_insert")
        if is_integrity_error(error):
            raced = _find_existing_run(db, tenant_id, logical_id)
            if raced:
                return raced, False
        raise


def get_decision_run(db, tenant_id: str, run_id: str) -> ReviewerDecisionRun | None:
    row = db.execute(
        "SELECT * FROM change_review_decision_runs WHERE tenant_id=? AND id=?",
        (tenant_id, run_id),
    ).fetchone()
    return _run_from_row(row) if row else None


def update_decision_run(
    db,
    tenant_id: str,
    run_id: str,
    *,
    status: str,
    total_findings: int | None = None,
    confirmed_count: int | None = None,
    rejected_count: int | None = None,
    needs_human_count: int | None = None,
) -> None:
    db.execute(
        "UPDATE change_review_decision_runs SET status=?, "
        "total_findings=COALESCE(?,total_findings), "
        "confirmed_count=COALESCE(?,confirmed_count), "
        "rejected_count=COALESCE(?,rejected_count), "
        "needs_human_count=COALESCE(?,needs_human_count), "
        "completed_at=CASE WHEN ? IN ('SUCCEEDED','PARTIAL','FAILED','CANCELLED') "
        "THEN now() ELSE completed_at END "
        "WHERE tenant_id=? AND id=?",
        (
            status,
            total_findings,
            confirmed_count,
            rejected_count,
            needs_human_count,
            status,
            tenant_id,
            run_id,
        ),
    )


def _assert_finding_in_session(db, tenant_id: str, session_id: str, finding_id: str) -> None:
    row = db.execute(
        "SELECT id FROM change_review_findings WHERE tenant_id=? AND session_id=? AND id=?",
        (tenant_id, session_id, finding_id),
    ).fetchone()
    if not row:
        raise ValueError(f"Finding 不属于当前 Session：{finding_id}")


def _assert_run_in_session(db, tenant_id: str, session_id: str, run_id: str) -> None:
    row = db.execute(
        "SELECT id FROM change_review_decision_runs WHERE tenant_id=? AND session_id=? AND id=?",
        (tenant_id, session_id, run_id),
    ).fetchone()
    if not row:
        raise ValueError(f"Decision Run 不属于当前 Session：{run_id}")


def create_decision(
    db,
    *,
    tenant_id: str,
    session_id: str,
    decision_run_id: str,
    finding_id: str,
    decision: str,
    severity: str | None = None,
    confidence: float | None = None,
    root_cause: str = "",
    reasoning_summary: str = "",
    canonical_finding_id: str | None = None,
    evidence: list[ReviewerEvidence] | None = None,
) -> ReviewerDecision:
    """追加一条裁决；同一 Finding 可有多条，历史永不覆盖。"""
    if decision not in {item.value for item in DecisionType}:
        raise ValueError(f"非法裁决：{decision}")
    _assert_run_in_session(db, tenant_id, session_id, decision_run_id)
    _assert_finding_in_session(db, tenant_id, session_id, finding_id)
    if canonical_finding_id:
        _assert_finding_in_session(db, tenant_id, session_id, canonical_finding_id)

    decision_id = str(uuid.uuid4())
    snapshot = [
        {
            "file_path": item.file_path,
            "start_line": item.start_line,
            "end_line": item.end_line,
            "quote": item.quote,
            "evidence_type": item.evidence_type,
            "validation_status": item.validation_status,
        }
        for item in (evidence or [])
    ]
    row = db.execute(
        "INSERT INTO change_review_decisions("
        "id,tenant_id,session_id,decision_run_id,finding_id,decision,severity,confidence,"
        "root_cause,reasoning_summary,canonical_finding_id,evidence_snapshot"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
        (
            decision_id,
            tenant_id,
            session_id,
            decision_run_id,
            finding_id,
            decision,
            severity,
            confidence,
            root_cause[:4000],
            reasoning_summary[:4000],
            canonical_finding_id,
            snapshot,
        ),
    ).fetchone()
    # evidence_snapshot 是决策行内的不可变副本；读取侧（Decision Detail API）
    # 查的是 change_review_decision_evidence，所以这里必须同时落表，否则
    # Evidence 面板在真实数据下恒为空。
    for item in evidence or []:
        create_decision_evidence(
            db,
            tenant_id=tenant_id,
            decision_id=decision_id,
            file_path=item.file_path,
            start_line=item.start_line,
            end_line=item.end_line,
            quote=item.quote,
            evidence_type=item.evidence_type,
            validation_status=item.validation_status,
        )
    return ReviewerDecision(
        id=str(row["id"]),
        tenant_id=tenant_id,
        session_id=session_id,
        decision_run_id=decision_run_id,
        finding_id=finding_id,
        decision=decision,
        severity=severity,
        confidence=confidence,
        root_cause=root_cause,
        reasoning_summary=reasoning_summary,
        canonical_finding_id=canonical_finding_id,
        evidence=list(evidence or []),
        created_at=_stamp(row["created_at"]),
    )


def get_decisions(
    db,
    tenant_id: str,
    session_id: str,
    *,
    finding_id: str | None = None,
    decision_run_id: str | None = None,
) -> list[ReviewerDecision]:
    sql = (
        "SELECT d.* FROM change_review_decisions d "
        "WHERE d.tenant_id=? AND d.session_id=?"
    )
    params: list[Any] = [tenant_id, session_id]
    if finding_id:
        sql += " AND d.finding_id=?"
        params.append(finding_id)
    if decision_run_id:
        sql += " AND d.decision_run_id=?"
        params.append(decision_run_id)
    sql += " ORDER BY d.sequence"
    rows = db.execute(sql, tuple(params)).fetchall()
    return [_decision_from_row(row) for row in rows]


def _decision_from_row(row) -> ReviewerDecision:
    raw = row["evidence_snapshot"] if not isinstance(row["evidence_snapshot"], str) else json.loads(row["evidence_snapshot"] or "[]")
    evidence = [
        ReviewerEvidence(
            file_path=str(item.get("file_path") or ""),
            start_line=item.get("start_line"),
            end_line=item.get("end_line"),
            quote=str(item.get("quote") or ""),
            evidence_type=str(item.get("evidence_type") or ""),
            validation_status=str(item.get("validation_status") or "UNVERIFIED"),
        )
        for item in (raw or [])
        if isinstance(item, dict)
    ]
    return ReviewerDecision(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        session_id=str(row["session_id"]),
        decision_run_id=str(row["decision_run_id"]),
        finding_id=str(row["finding_id"]),
        decision=row["decision"],
        severity=row["severity"],
        confidence=float(row["confidence"]) if row["confidence"] is not None else None,
        root_cause=row["root_cause"] or "",
        reasoning_summary=row["reasoning_summary"] or "",
        canonical_finding_id=str(row["canonical_finding_id"]) if row["canonical_finding_id"] else None,
        evidence=evidence,
        created_at=_stamp(row["created_at"]),
    )


def create_decision_evidence(
    db,
    *,
    tenant_id: str,
    decision_id: str,
    file_path: str = "",
    start_line: int | None = None,
    end_line: int | None = None,
    quote: str = "",
    evidence_type: str = "",
    validation_status: str = "UNVERIFIED",
) -> ReviewerEvidence:
    exists = db.execute(
        "SELECT id FROM change_review_decisions WHERE tenant_id=? AND id=?",
        (tenant_id, decision_id),
    ).fetchone()
    if not exists:
        raise ValueError(f"Decision 不存在：{decision_id}")
    db.execute(
        "INSERT INTO change_review_decision_evidence("
        "id,tenant_id,decision_id,file_path,start_line,end_line,quote,evidence_type,validation_status"
        ") VALUES(?,?,?,?,?,?,?,?,?)",
        (
            str(uuid.uuid4()),
            tenant_id,
            decision_id,
            file_path[:500],
            start_line,
            end_line,
            quote[:2000],
            evidence_type[:64],
            validation_status,
        ),
    )
    return ReviewerEvidence(
        file_path=file_path,
        start_line=start_line,
        end_line=end_line,
        quote=quote,
        evidence_type=evidence_type,
        validation_status=validation_status,
    )


def append_human_decision(
    db,
    *,
    tenant_id: str,
    decision_id: str,
    actor_user_id: str,
    action: str,
    new_decision: str = "",
    reason: str = "",
    resolution_id: str | None = None,
) -> HumanDecision:
    """追加人工裁决；从不改写已有 Decision 行。"""
    if action not in HUMAN_ACTIONS:
        raise ValueError(f"非法人工动作：{action}")
    current = db.execute(
        "SELECT decision FROM change_review_decisions WHERE tenant_id=? AND id=?",
        (tenant_id, decision_id),
    ).fetchone()
    if not current:
        raise ValueError(f"Decision 不存在：{decision_id}")
    human_id = str(uuid.uuid4())
    row = db.execute(
        "INSERT INTO change_review_human_decisions("
        "id,tenant_id,decision_id,actor_user_id,action,previous_decision,new_decision,"
        "reason,resolution_id"
        ") VALUES(?,?,?,?,?,?,?,?,?) RETURNING *",
        (
            human_id,
            tenant_id,
            decision_id,
            actor_user_id,
            action,
            current["decision"],
            new_decision,
            reason[:2000],
            resolution_id,
        ),
    ).fetchone()
    return HumanDecision(
        id=str(row["id"]),
        tenant_id=tenant_id,
        decision_id=decision_id,
        actor_user_id=actor_user_id,
        action=action,
        previous_decision=row["previous_decision"] or "",
        new_decision=row["new_decision"] or "",
        reason=row["reason"] or "",
        resolution_id=str(row["resolution_id"]) if row["resolution_id"] else None,
        created_at=_stamp(row["created_at"]),
    )


def get_decision_history(db, tenant_id: str, decision_id: str) -> dict[str, Any]:
    """返回 Reviewer 裁决 + 全部人工裁决历史，最新有效裁决在最后。"""
    row = db.execute(
        "SELECT * FROM change_review_decisions WHERE tenant_id=? AND id=?",
        (tenant_id, decision_id),
    ).fetchone()
    if not row:
        return {}
    humans = db.execute(
        "SELECT * FROM change_review_human_decisions "
        "WHERE tenant_id=? AND decision_id=? ORDER BY sequence",
        (tenant_id, decision_id),
    ).fetchall()
    decision = _decision_from_row(row)
    return {
        "decision": {
            "id": decision.id,
            "sessionId": decision.session_id,
            "findingId": decision.finding_id,
            "decision": decision.decision,
            "severity": decision.severity,
            "confidence": decision.confidence,
            "canonicalFindingId": decision.canonical_finding_id,
            "reasoningSummary": decision.reasoning_summary,
            "createdAt": decision.created_at,
        },
        "humanDecisions": [
            {
                "id": str(item["id"]),
                "action": item["action"],
                "previousDecision": item["previous_decision"] or "",
                "newDecision": item["new_decision"] or "",
                "reason": item["reason"] or "",
                "createdAt": _stamp(item["created_at"]),
            }
            for item in humans
        ],
        "effectiveDecision": (humans[-1]["new_decision"] or decision.decision)
        if humans
        else decision.decision,
    }

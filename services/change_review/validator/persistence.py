"""Validator 持久化（B3-05-06/07）：验证记录 + 追加式 VALIDATED 决策。

对应 V113：
- ``change_review_validation_runs``    一次验证运行（幂等键 + 状态机）；
- ``change_review_validation_checks``  每个检查项留痕；
- ``change_review_decisions.stage='VALIDATED'`` 验证通过后**追加**一行。

幂等（B3-05-07）：
- 同 ``request_hash`` 且非 FAILED -> 复用原验证结果（唯一索引兜底）；
- 同键不同输入 -> ``IdempotencyConflict`` 拒绝（指纹防御性复核）；
- FAILED 不占键 -> 可重试，但原执行记录保留；
- 输入指纹变化（人工追加动作）-> 新运行追加，旧行保留。

事务边界：验证全程确定性、无 LLM；Tx B（存 checks + 追加 VALIDATED +
收尾 run）单一提交，失败不留半条 VALIDATED。
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from services.api.database import is_integrity_error
from services.change_review.validator.enums import (
    ExecutionStatus,
    FinalResult,
    RESULT_BY_STATUS,
)
from services.change_review.validator.exceptions import (
    IdempotencyConflict,
    ValidationStateError,
)
from services.change_review.validator.models import (
    VALIDATOR_VERSION,
    ValidationCheck,
    ValidationInput,
    ValidationResult,
    excerpt_hash,
)


def _stamp(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def find_validation_run(
    db,
    tenant_id: str,
    request_hash: str,
) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM change_review_validation_runs "
        "WHERE tenant_id=? AND request_hash=? AND status<>'FAILED' "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, request_hash),
    ).fetchone()
    return _run_from_row(row) if row else None


def _run_from_row(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "sessionId": str(row["session_id"]),
        "decisionRunId": str(row["decision_run_id"]),
        "decisionId": str(row["decision_id"]),
        "requestHash": row["request_hash"],
        "inputFingerprint": row["input_fingerprint"],
        "status": row["status"],
        "result": row["result"],
        "validatorVersion": row["validator_version"],
        "error": row["error"] or "",
        "startedAt": _stamp(row["started_at"]),
        "completedAt": _stamp(row["completed_at"]),
        "createdAt": _stamp(row["created_at"]),
    }


def claim_validation_run(
    db,
    validation_input: ValidationInput,
    *,
    validator_version: str = VALIDATOR_VERSION,
) -> dict[str, Any]:
    """Tx A：登记验证运行（QUEUED -> RUNNING）。

    - 同键已有非 FAILED 运行 -> 幂等复用（上层短路）或指纹不符拒绝；
    - 并发插入 -> 唯一索引兜底，输家重读复用。
    """
    request_hash = validation_input.request_hash(validator_version=validator_version)
    existing = find_validation_run(db, validation_input.tenant_id, request_hash)
    if existing is not None:
        # 同键不同输入防御：现存行的指纹必须与当前输入一致。
        if existing["inputFingerprint"] != validation_input.input_fingerprint():
            raise IdempotencyConflict("同幂等键的既有验证输入指纹不一致，拒绝复用")
        return {**existing, "reused": True}

    run_id = str(uuid.uuid4())
    now = datetime.now(UTC)
    try:
        db.execute("SAVEPOINT validation_run_insert")
        row = db.execute(
            "INSERT INTO change_review_validation_runs("
            "id,tenant_id,session_id,decision_run_id,decision_id,"
            "request_hash,input_fingerprint,status,validator_version,started_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?) RETURNING *",
            (
                run_id,
                validation_input.tenant_id,
                validation_input.session_id,
                validation_input.decision_run_id,
                validation_input.decision_id,
                request_hash,
                validation_input.input_fingerprint(),
                ExecutionStatus.RUNNING,
                validator_version,
                now,
            ),
        ).fetchone()
        db.execute("RELEASE SAVEPOINT validation_run_insert")
    except Exception as error:  # noqa: BLE001 - 并发同键统一转复用
        db.execute("ROLLBACK TO SAVEPOINT validation_run_insert")
        if is_integrity_error(error):
            raced = find_validation_run(db, validation_input.tenant_id, request_hash)
            if raced is not None:
                return {**raced, "reused": True}
        raise
    return {**_run_from_row(row), "reused": False}


def save_checks(
    db,
    tenant_id: str,
    validation_run_id: str,
    checks: tuple[ValidationCheck, ...] | list[ValidationCheck],
) -> None:
    for check in checks:
        db.execute(
            "INSERT INTO change_review_validation_checks("
            "id,tenant_id,validation_run_id,check_code,status,"
            "evidence_ref,failure_code,details"
            ") VALUES(?,?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()),
                tenant_id,
                validation_run_id,
                check.check_code,
                check.status,
                check.evidence_ref[:200],
                check.failure_code,
                check.details[:2000],
            ),
        )


def finish_validation_run(
    db,
    tenant_id: str,
    validation_run_id: str,
    *,
    status: str,
    error: str = "",
) -> None:
    """Tx B 收尾：终结验证运行并写 result。"""
    result = RESULT_BY_STATUS.get(status)
    db.execute(
        "UPDATE change_review_validation_runs SET "
        "status=?, result=?, error=?, completed_at=? "
        "WHERE tenant_id=? AND id=? AND status='RUNNING'",
        (
            status,
            result,
            (error or "")[:2000],
            datetime.now(UTC),
            tenant_id,
            validation_run_id,
        ),
    )


def append_validated_decision(
    db,
    *,
    tenant_id: str,
    session_id: str,
    decision_run_id: str,
    source_decision_id: str,
    validation_run_id: str,
    verdict: str,
    severity: str | None = None,
    confidence: float | None = None,
    reasoning_summary: str = "",
    canonical_finding_id: str | None = None,
    evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """验证通过后**追加**一条 stage='VALIDATED' 决策。

    绝不 UPDATE/DELETE 原 PROPOSED 行；同源决策重复收尾由调用方的
    幂等短路拦下，此处再以唯一约束防御。
    """
    from services.change_review.reviewer.decision_persistence import create_decision
    from services.change_review.reviewer.models import ReviewerEvidence

    evidence_items = [
        ReviewerEvidence(
            file_path=str(item.get("file_path") or ""),
            start_line=item.get("start_line"),
            end_line=item.get("end_line"),
            quote=str(item.get("quote") or ""),
            evidence_type=str(item.get("evidence_type") or ""),
            validation_status=str(item.get("validation_status") or "VALID"),
        )
        for item in (evidence or [])
    ]
    decision = create_decision(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        decision_run_id=decision_run_id,
        finding_id=_finding_id_of(db, tenant_id, source_decision_id),
        decision=verdict,
        severity=severity,
        confidence=confidence,
        root_cause=f"validated:{validation_run_id}",
        reasoning_summary=reasoning_summary[:2000],
        canonical_finding_id=canonical_finding_id,
        evidence=evidence_items,
    )
    # create_decision 写入默认 stage='PROPOSED'；本行是验证产物，改标
    # VALIDATED —— 唯一对该行自身的更新，PROPOSED 原行不受影响。
    db.execute(
        "UPDATE change_review_decisions SET stage='VALIDATED' "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, decision.id),
    )
    return {
        "id": decision.id,
        "findingId": decision.finding_id,
        "verdict": decision.decision,
        "stage": FinalResult.VALIDATED,
        "sourceDecisionId": source_decision_id,
    }


def _finding_id_of(db, tenant_id: str, decision_id: str) -> str:
    row = db.execute(
        "SELECT finding_id FROM change_review_decisions WHERE tenant_id=? AND id=?",
        (tenant_id, decision_id),
    ).fetchone()
    return str(row["finding_id"]) if row else ""


def load_validation_checks(
    db,
    tenant_id: str,
    validation_run_id: str,
) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_validation_checks "
        "WHERE tenant_id=? AND validation_run_id=? ORDER BY created_at, id",
        (tenant_id, validation_run_id),
    ).fetchall()
    return [
        {
            "checkCode": row["check_code"],
            "status": row["status"],
            "evidenceRef": row["evidence_ref"] or "",
            "failureCode": row["failure_code"] or "",
            "details": row["details"] or "",
        }
        for row in rows
    ]


def load_validation_history(
    db,
    tenant_id: str,
    decision_id: str,
) -> list[dict[str, Any]]:
    """某决策的全部验证运行（追加历史，含 FAILED 重试记录）。"""
    rows = db.execute(
        "SELECT * FROM change_review_validation_runs "
        "WHERE tenant_id=? AND decision_id=? ORDER BY created_at, id",
        (tenant_id, decision_id),
    ).fetchall()
    history = []
    for row in rows:
        item = _run_from_row(row)
        item["checks"] = load_validation_checks(db, tenant_id, item["id"])
        history.append(item)
    return history

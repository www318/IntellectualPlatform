"""Human Review 服务层。

关键约束：
* 人工裁决只写 Human Review 领域表，绝不 UPDATE/DELETE Reviewer 的 Finding，
  也不直接改 DecisionStage；
* ACCEPT 之后由正式 Validator 决定是否产生 VALIDATED，二者状态独立；
* 裁决 + 历史 + 审计 + 幂等记录在同一事务提交；
* Validation 在提交之后单独触发，失败不回滚已成立的人工裁决。
"""
from __future__ import annotations

from typing import Any

from services.change_review.human_review import idempotency, policies, repository, transitions
from services.change_review.human_review.exceptions import (
    AssignmentExists,
    AssignmentNotFound,
    DecisionNotFound,
    IdempotencyConflict,
    InvalidVerdict,
    VersionConflict,
)
from services.change_review.human_review.models import (
    SUBMITTABLE_STATUSES,
    AssignmentStatus,
    HumanVerdict,
)

MIN_REASON = 1
MAX_REASON = 2000


def _parse_verdict(value: str) -> HumanVerdict:
    try:
        return HumanVerdict(value)
    except ValueError:
        raise InvalidVerdict(f"非法裁决：{value}") from None


def _clean_reason(reason: str) -> str:
    text = (reason or "").strip()
    if len(text) < MIN_REASON:
        raise InvalidVerdict("审核理由不能为空")
    if len(text) > MAX_REASON:
        raise InvalidVerdict(f"审核理由不能超过 {MAX_REASON} 字符")
    return text


def create_assignment(
    db,
    *,
    tenant_id: str,
    session_id: str,
    decision_id: str,
    created_by: str,
    assigned_user_id: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    policies.require_can_assign(db, tenant_id=tenant_id, user_id=created_by)
    decision = repository.decision_in_session(db, tenant_id, session_id, decision_id)
    if not decision:
        raise DecisionNotFound("Decision 不存在或不属于该会话")
    try:
        assignment = repository.create_assignment(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            decision_id=decision_id,
            created_by=created_by,
            assigned_user_id=assigned_user_id,
        )
    except Exception as error:  # noqa: BLE001 - 部分唯一索引兜底并发重复创建
        from services.api.database import is_integrity_error

        db.rollback()
        if is_integrity_error(error):
            raise AssignmentExists("该 Decision 已有未终结的审核任务") from None
        raise
    repository.insert_audit(
        db,
        tenant_id=tenant_id,
        assignment_id=assignment["id"],
        human_decision_id=None,
        actor_user_id=created_by,
        action="assignment_created",
        previous_status=None,
        new_status=AssignmentStatus.PENDING.value,
        version=assignment["version"],
        request_id=request_id,
        detail={"decisionId": decision_id, "assignedUserId": assigned_user_id},
    )
    db.commit()
    return assignment


def submit_verdict(
    db,
    *,
    tenant_id: str,
    session_id: str,
    assignment_id: str,
    actor_user_id: str,
    verdict: str,
    reason: str,
    expected_version: int,
    idempotency_key: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    parsed = _parse_verdict(verdict)
    cleaned = _clean_reason(reason)
    payload = {
        "assignmentId": assignment_id,
        "verdict": parsed.value,
        "reason": cleaned,
        "expectedVersion": int(expected_version),
    }
    digest = idempotency.request_hash(payload)

    if idempotency_key:
        cached = idempotency.lookup(db, tenant_id, actor_user_id, idempotency_key)
        if cached:
            if (cached["request_hash"] or "").strip() != digest:
                raise IdempotencyConflict("同一 Idempotency-Key 被用于不同请求")
            return {**idempotency.decode(cached), "replayed": True}

    assignment = repository.load_assignment(db, tenant_id, session_id, assignment_id)
    if not assignment:
        raise AssignmentNotFound("审核任务不存在或不属于该会话")
    policies.require_can_review(db, tenant_id=tenant_id, user_id=actor_user_id, assignment=assignment)
    new_status = transitions.assert_can_submit(assignment["status"], parsed)

    previous = repository.latest_human_decision(db, tenant_id, assignment_id)
    updated = repository.update_assignment_versioned(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        assignment_id=assignment_id,
        expected_version=int(expected_version),
        new_status=new_status.value,
        actor_user_id=actor_user_id,
        from_statuses=tuple(status.value for status in SUBMITTABLE_STATUSES),
    )
    if not updated:
        db.rollback()
        latest = repository.load_assignment(db, tenant_id, session_id, assignment_id)
        raise VersionConflict(
            "审核任务版本已变化，请重新读取后再提交",
            latest=repository.assignment_row(latest) if latest else None,
        )

    decision = repository.decision_in_session(
        db, tenant_id, session_id, str(assignment["decision_id"])
    )
    human = repository.insert_human_decision(
        db,
        tenant_id=tenant_id,
        assignment_id=assignment_id,
        decision_id=str(assignment["decision_id"]),
        actor_user_id=actor_user_id,
        verdict=parsed.value,
        reason=cleaned,
        expected_version=int(expected_version),
        request_id=request_id,
        # previous_decision 记录「被审核的系统决策值」，用于 Validator 的状态衔接校验；
        # 人工裁决之间的版本链在 history 表中，二者语义不同。
        previous_decision=str(decision["decision"]) if decision else "",
    )
    repository.insert_history(
        db,
        tenant_id=tenant_id,
        assignment_id=assignment_id,
        human_decision_id=human["id"],
        previous_version=int(assignment["version"]),
        new_version=int(updated["version"]),
        previous_verdict=previous["verdict"] if previous else None,
        new_verdict=parsed.value,
        changed_by=actor_user_id,
        change_reason=cleaned,
    )
    repository.insert_audit(
        db,
        tenant_id=tenant_id,
        assignment_id=assignment_id,
        human_decision_id=human["id"],
        actor_user_id=actor_user_id,
        action="verdict_submitted",
        previous_status=assignment["status"],
        new_status=new_status.value,
        version=int(updated["version"]),
        request_id=request_id,
        detail={"verdict": parsed.value, "reasonLength": len(cleaned)},
    )

    response = {
        "assignment": repository.assignment_row(updated),
        "humanDecision": human,
        "history": repository.list_history(db, tenant_id, assignment_id),
        "validation": None,
        "replayed": False,
    }
    if idempotency_key:
        idempotency.store(
            db,
            tenant_id=tenant_id,
            user_id=actor_user_id,
            key=idempotency_key,
            digest=digest,
            status_code=200,
            response=response,
        )
    db.commit()

    # 提交已成立；Validation 在独立事务里执行，失败不影响人工裁决本身。
    if parsed is HumanVerdict.ACCEPT:
        response["validation"] = _trigger_validation(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            decision_id=str(assignment["decision_id"]),
        )
    else:
        response["validation"] = {
            "status": "NOT_TRIGGERED",
            "reason": "只有 ACCEPT 才进入正式验证流程",
        }
    return response


def withdraw(
    db,
    *,
    tenant_id: str,
    session_id: str,
    assignment_id: str,
    actor_user_id: str,
    expected_version: int,
    reason: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    assignment = repository.load_assignment(db, tenant_id, session_id, assignment_id)
    if not assignment:
        raise AssignmentNotFound("审核任务不存在或不属于该会话")
    policies.require_can_review(db, tenant_id=tenant_id, user_id=actor_user_id, assignment=assignment)
    transitions.assert_can_withdraw(assignment["status"])
    updated = repository.update_assignment_versioned(
        db,
        tenant_id=tenant_id,
        session_id=session_id,
        assignment_id=assignment_id,
        expected_version=int(expected_version),
        new_status=AssignmentStatus.WITHDRAWN.value,
        actor_user_id=actor_user_id,
        from_statuses=tuple(status.value for status in SUBMITTABLE_STATUSES),
    )
    if not updated:
        db.rollback()
        latest = repository.load_assignment(db, tenant_id, session_id, assignment_id)
        raise VersionConflict(
            "审核任务版本已变化，请重新读取后再撤销",
            latest=repository.assignment_row(latest) if latest else None,
        )
    repository.insert_audit(
        db,
        tenant_id=tenant_id,
        assignment_id=assignment_id,
        human_decision_id=None,
        actor_user_id=actor_user_id,
        action="assignment_withdrawn",
        previous_status=assignment["status"],
        new_status=AssignmentStatus.WITHDRAWN.value,
        version=int(updated["version"]),
        request_id=request_id,
        detail={"reason": (reason or "")[:500]},
    )
    db.commit()
    return repository.assignment_row(updated)


#: 进入人工队列的决策结论：需要人工判断，或证据不足无法自动收敛。
QUEUE_VERDICTS = ("NEEDS_HUMAN", "INSUFFICIENT_EVIDENCE")


def queue(
    db,
    *,
    tenant_id: str,
    session_id: str,
    user_id: str,
) -> dict[str, Any]:
    """人工审核队列：待人工处理的 Decision + 其审核任务与历史。

    与只读视图的区别：这里把 assignment 一起带出，并给出当前用户是否真的
    可以提交裁决（``canSubmit``）或需要先开审核任务（``canCreateAssignment``）。
    """
    decision_rows = db.execute(
        "SELECT d.id,d.sequence,d.finding_id,d.decision,d.severity,d.confidence,d.stage,"
        "d.created_at,f.title,f.file_path,f.start_line,f.end_line "
        "FROM change_review_decisions d "
        "JOIN change_review_findings f "
        "  ON f.tenant_id=d.tenant_id AND f.id=d.finding_id "
        "WHERE d.tenant_id=? AND d.session_id=? ORDER BY d.sequence",
        (tenant_id, session_id),
    ).fetchall()
    human_rows = db.execute(
        "SELECT h.* FROM change_review_human_decisions h "
        "JOIN change_review_decisions d "
        "  ON d.tenant_id=h.tenant_id AND d.id=h.decision_id "
        "WHERE h.tenant_id=? AND d.session_id=? ORDER BY h.sequence",
        (tenant_id, session_id),
    ).fetchall()
    by_decision: dict[str, list[dict[str, Any]]] = {}
    for row in human_rows:
        by_decision.setdefault(str(row["decision_id"]), []).append(
            repository.human_decision_row(row)
        )

    assignments = repository.list_assignments(
        db, tenant_id, session_id, limit=200
    )
    open_by_decision: dict[str, dict[str, Any]] = {}
    for assignment in assignments:
        decision_id = assignment["decisionId"]
        if (
            assignment["status"] in {status.value for status in SUBMITTABLE_STATUSES}
            and decision_id not in open_by_decision
        ):
            open_by_decision[decision_id] = assignment

    items = []
    for row in decision_rows:
        decision_id = str(row["id"])
        history = by_decision.get(decision_id, [])
        open_assignment = open_by_decision.get(decision_id)
        verdict = row["decision"]
        if verdict not in QUEUE_VERDICTS and not history and not open_assignment:
            continue
        can_submit = bool(
            open_assignment
            and policies.can_review(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                assignment={
                    "assigned_user_id": open_assignment["assignedUserId"],
                },
            )
        )
        can_create = bool(
            verdict in QUEUE_VERDICTS and open_assignment is None
        )
        items.append(
            {
                "decisionId": decision_id,
                "sequence": int(row["sequence"] or 0),
                "verdict": verdict,
                "severity": row["severity"],
                "confidence": float(row["confidence"])
                if row["confidence"] is not None
                else None,
                "stage": row["stage"],
                "findingId": str(row["finding_id"]),
                "findingTitle": row["title"],
                "filePath": row["file_path"],
                "startLine": row["start_line"],
                "endLine": row["end_line"],
                "createdAt": repository.stamp(row["created_at"]),
                "humanDecisions": history,
                "assignment": {
                    "id": open_assignment["id"],
                    "status": open_assignment["status"],
                    "version": int(open_assignment["version"]),
                    "assignedUserId": open_assignment["assignedUserId"],
                    "canSubmit": can_submit,
                }
                if open_assignment
                else None,
                "canSubmit": can_submit,
                "canCreateAssignment": can_create,
            }
        )
    return {
        "sessionId": session_id,
        "canSubmit": any(item["canSubmit"] for item in items),
        "canCreateAssignment": any(item["canCreateAssignment"] for item in items),
        "items": items,
    }


def list_assignments(
    db,
    *,
    tenant_id: str,
    session_id: str,
    status: str | None = None,
    decision_id: str | None = None,
    assigned_user_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    items = repository.list_assignments(
        db,
        tenant_id,
        session_id,
        status=status,
        decision_id=decision_id,
        assigned_user_id=assigned_user_id,
        limit=limit,
        offset=offset,
    )
    return {"sessionId": session_id, "items": items, "limit": limit, "offset": offset}


def detail(db, *, tenant_id: str, session_id: str, assignment_id: str) -> dict[str, Any]:
    assignment = repository.load_assignment(db, tenant_id, session_id, assignment_id)
    if not assignment:
        raise AssignmentNotFound("审核任务不存在或不属于该会话")
    decision_id = str(assignment["decision_id"])
    decision = repository.decision_in_session(db, tenant_id, session_id, decision_id)
    if not decision:
        raise DecisionNotFound("关联 Decision 不存在")
    finding = db.execute(
        "SELECT id,category,severity,title,description,file_path,start_line,end_line,quote,"
        "verification_status FROM change_review_findings "
        "WHERE tenant_id=? AND session_id=? AND id=?",
        (tenant_id, session_id, str(decision["finding_id"])),
    ).fetchone()
    evidence = db.execute(
        "SELECT id,file_path,start_line,end_line,quote,evidence_type,validation_status,excerpt_hash "
        "FROM change_review_decision_evidence WHERE tenant_id=? AND decision_id=? "
        "ORDER BY created_at,id",
        (tenant_id, decision_id),
    ).fetchall()
    reviewer = None
    if decision["reviewer_execution_id"]:
        execution = db.execute(
            "SELECT id,status,provider,model,prompt_version,prompt_tokens,completion_tokens,"
            "latency_ms,cost_usd,error FROM change_review_reviewer_executions "
            "WHERE tenant_id=? AND session_id=? AND decision_run_id=? AND id=?",
            (tenant_id, session_id, str(decision["decision_run_id"]), str(decision["reviewer_execution_id"])),
        ).fetchone()
        if execution:
            reviewer = {
                "id": str(execution["id"]),
                "status": execution["status"],
                "provider": execution["provider"],
                "model": execution["model"],
                "promptVersion": execution["prompt_version"],
                "promptTokens": int(execution["prompt_tokens"] or 0),
                "completionTokens": int(execution["completion_tokens"] or 0),
                "latencyMs": int(execution["latency_ms"] or 0),
                "costUsd": float(execution["cost_usd"] or 0),
                "error": execution["error"] or "",
            }
    resolutions = db.execute(
        "SELECT * FROM change_review_conflict_resolutions "
        "WHERE tenant_id=? AND decision_run_id=? ORDER BY created_at,id",
        (tenant_id, str(decision["decision_run_id"])),
    ).fetchall()
    related = [
        {
            "id": str(row["id"]),
            "conflictType": row["conflict_type"],
            "resolution": row["resolution"],
            "status": row["status"],
            "rationale": row["rationale"] or "",
        }
        for row in resolutions
    ]
    from services.change_review.validator.persistence import load_validation_history

    return {
        "assignment": repository.assignment_row(assignment),
        "decision": {
            "id": str(decision["id"]),
            "decisionRunId": str(decision["decision_run_id"]),
            "findingId": str(decision["finding_id"]),
            "verdict": decision["decision"],
            "severity": decision["severity"],
            "confidence": float(decision["confidence"])
            if decision["confidence"] is not None
            else None,
            "stage": decision["stage"],
            "sequence": int(decision["sequence"] or 0),
            "reasoningSummary": decision["reasoning_summary"] or "",
            "createdAt": repository.stamp(decision["created_at"]),
        },
        "finding": {
            "id": str(finding["id"]),
            "category": finding["category"],
            "severity": finding["severity"],
            "title": finding["title"],
            "description": finding["description"],
            "filePath": finding["file_path"],
            "startLine": finding["start_line"],
            "endLine": finding["end_line"],
            "quote": finding["quote"],
            "verificationStatus": finding["verification_status"],
        }
        if finding
        else None,
        "evidence": [
            {
                "id": str(row["id"]),
                "filePath": row["file_path"],
                "startLine": row["start_line"],
                "endLine": row["end_line"],
                "quote": row["quote"],
                "type": row["evidence_type"],
                "validationStatus": row["validation_status"],
                "excerptHash": (row["excerpt_hash"] or "").strip() or None,
            }
            for row in evidence
        ],
        "reviewerExecution": reviewer,
        "conflictResolutions": related,
        "humanDecisions": repository.list_human_decisions(db, tenant_id, assignment_id),
        "history": repository.list_history(db, tenant_id, assignment_id),
        "audit": repository.list_audit(db, tenant_id, assignment_id),
        "validationHistory": load_validation_history(db, tenant_id, decision_id),
        "canSubmit": assignment["status"] in {status.value for status in SUBMITTABLE_STATUSES},
    }


def history(db, *, tenant_id: str, session_id: str, assignment_id: str) -> dict[str, Any]:
    assignment = repository.load_assignment(db, tenant_id, session_id, assignment_id)
    if not assignment:
        raise AssignmentNotFound("审核任务不存在或不属于该会话")
    return {
        "assignment": repository.assignment_row(assignment),
        "humanDecisions": repository.list_human_decisions(db, tenant_id, assignment_id),
        "history": repository.list_history(db, tenant_id, assignment_id),
        "audit": repository.list_audit(db, tenant_id, assignment_id),
    }


def _trigger_validation(db, *, tenant_id: str, session_id: str, decision_id: str) -> dict[str, Any]:
    """在人工裁决提交之后调用正式 Validator。

    人工 ACCEPT 不直接写 VALIDATED；这里只负责「请求验证」，结果完全由
    Validator 决定。失败时记录原因，不回滚已经成立的人工裁决。
    """
    try:
        row = db.execute(
            "SELECT stage FROM change_review_decisions "
            "WHERE tenant_id=? AND session_id=? AND id=?",
            (tenant_id, session_id, decision_id),
        ).fetchone()
        if row and row["stage"] == "VALIDATED":
            return {"status": "SKIPPED", "reason": "ALREADY_VALIDATED"}
        from services.change_review.validator.service import run_decision_validation

        result = run_decision_validation(db, tenant_id, session_id, decision_id)
        return {
            "status": "COMPLETED",
            "result": result.get("result"),
            "validationRunId": result.get("validationRunId"),
            "validatedDecisionId": result.get("validatedDecisionId"),
            "reused": bool(result.get("reused")),
        }
    except Exception as error:  # noqa: BLE001 - 验证失败不能影响人工裁决
        try:
            db.rollback()
        except Exception:  # pragma: no cover - 连接已失效时忽略
            pass
        return {"status": "FAILED", "error": str(error)[:500]}

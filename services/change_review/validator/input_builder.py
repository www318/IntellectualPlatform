"""Validator 输入装配（B3-05-01 输入契约的执行面）。

从既有持久化产物按 ID 装配验证材料，全程逐资源属主校验
（对齐 B3-02 ContextAccess 风格）：跨租户/跨会话引用直接拒绝。

不重新执行任何上游步骤——PROPOSED / 冲突裁决 / 人工历史 /
冻结 Digest 都是库中实体。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from services.change_review.reviewer.context_builder import decode_stored_snapshot
from services.change_review.validator.exceptions import ValidatorInputError
from services.change_review.validator.models import ValidationInput


@dataclass
class ValidationMaterials:
    """验证所需的全部冻结材料（只读）。"""

    finding: dict[str, Any] = field(default_factory=dict)
    proposed_decision: dict[str, Any] = field(default_factory=dict)
    digest_files: dict[str, Any] = field(default_factory=dict)
    conflict_groups: list[dict[str, Any]] = field(default_factory=list)
    conflict_resolutions: list[dict[str, Any]] = field(default_factory=list)
    human_decisions: list[dict[str, Any]] = field(default_factory=list)
    reviewer_execution: dict[str, Any] | None = None
    context_snapshot: dict[str, Any] = field(default_factory=dict)


def build_validation_input(
    db,
    tenant_id: str,
    session_id: str,
    decision_id: str,
) -> tuple[ValidationInput, ValidationMaterials]:
    """装配 ValidationInput + 冻结材料；任何属主不符即拒绝。"""
    decision = _load_decision(db, tenant_id, session_id, decision_id)
    finding = _load_finding(db, tenant_id, session_id, str(decision["finding_id"]))
    session_row = _load_session(db, tenant_id, session_id)
    digest_files = _load_digest_files(db, tenant_id, session_row)

    run_row = db.execute(
        "SELECT * FROM change_review_decision_runs WHERE tenant_id=? AND id=?",
        (tenant_id, decision["decision_run_id"]),
    ).fetchone()
    if run_row is None:
        raise ValidatorInputError("Decision Run 不存在")
    snapshot = decode_stored_snapshot(run_row["context_snapshot"])
    fingerprint = str(run_row["context_fingerprint"] or "")

    conflict_groups = _load_conflict_groups(db, tenant_id, session_id, str(decision["finding_id"]))
    resolutions = _load_resolutions(db, tenant_id, str(decision["decision_run_id"]))
    human_decisions = _load_human_decisions(db, tenant_id, decision_id)
    execution = _load_reviewer_execution(db, tenant_id, decision)

    validation_input = ValidationInput(
        tenant_id=tenant_id,
        session_id=session_id,
        decision_run_id=str(decision["decision_run_id"]),
        finding_id=str(decision["finding_id"]),
        decision_id=decision_id,
        reviewer_execution_id=str(decision["reviewer_execution_id"])
        if decision["reviewer_execution_id"]
        else None,
        conflict_resolution_id=resolutions[0]["id"] if resolutions else None,
        human_decision_id=human_decisions[-1]["id"] if human_decisions else None,
        context_fingerprint=fingerprint,
    )
    materials = ValidationMaterials(
        finding=finding,
        proposed_decision=decision,
        digest_files=digest_files,
        conflict_groups=conflict_groups,
        conflict_resolutions=resolutions,
        human_decisions=human_decisions,
        reviewer_execution=execution,
        context_snapshot=snapshot,
    )
    return validation_input, materials


def _load_decision(db, tenant_id: str, session_id: str, decision_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT * FROM change_review_decisions WHERE tenant_id=? AND id=?",
        (tenant_id, decision_id),
    ).fetchone()
    if row is None:
        raise ValidatorInputError("Decision 不存在")
    if str(row["session_id"]) != session_id:
        raise ValidatorInputError("Decision 不属于当前审查会话")
    return {
        "id": str(row["id"]),
        "finding_id": str(row["finding_id"]),
        "decision_run_id": str(row["decision_run_id"]),
        "decision": row["decision"],
        "severity": row["severity"],
        "confidence": float(row["confidence"]) if row["confidence"] is not None else None,
        "canonical_finding_id": str(row["canonical_finding_id"])
        if row["canonical_finding_id"]
        else None,
        "reasoning_summary": row["reasoning_summary"] or "",
        "stage": row["stage"],
        "reviewer_execution_id": row["reviewer_execution_id"],
    }


def _load_finding(db, tenant_id: str, session_id: str, finding_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT * FROM change_review_findings WHERE tenant_id=? AND id=?",
        (tenant_id, finding_id),
    ).fetchone()
    if row is None:
        raise ValidatorInputError("Finding 不存在")
    if str(row["session_id"]) != session_id:
        raise ValidatorInputError("Finding 不属于当前审查会话")
    return {
        "id": str(row["id"]),
        "tenantId": str(row["tenant_id"]),
        "sessionId": str(row["session_id"]),
        "category": row["category"] or "",
        "severity": row["severity"] or "",
        "title": row["title"] or "",
        "file_path": (row["file_path"] or "").lstrip("./"),
        "start_line": int(row["start_line"]) if row["start_line"] is not None else None,
        "end_line": int(row["end_line"]) if row["end_line"] is not None else None,
        "quote": row["quote"] or "",
        "verification_status": row["verification_status"] or "",
    }


def _load_session(db, tenant_id: str, session_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT id, tenant_id, digest_id FROM change_review_sessions "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, session_id),
    ).fetchone()
    if row is None:
        raise ValidatorInputError("Review Session 不存在")
    return {"id": str(row["id"]), "digest_id": str(row["digest_id"])}


def _load_digest_files(db, tenant_id: str, session_row: dict[str, Any]) -> dict[str, Any]:
    row = db.execute(
        "SELECT digest FROM change_digests WHERE tenant_id=? AND id=?",
        (tenant_id, session_row["digest_id"]),
    ).fetchone()
    if row is None:
        raise ValidatorInputError("Change Digest 不存在")
    digest = row["digest"]
    if isinstance(digest, str) and digest:
        import json

        try:
            digest = json.loads(digest)
        except json.JSONDecodeError:
            digest = {}
    files = {}
    for item in (digest or {}).get("files") or []:
        if isinstance(item, dict) and item.get("path"):
            path = str(item["path"]).replace("\\", "/").lstrip("./")
            files[path] = item
    return files


def _load_conflict_groups(db, tenant_id: str, session_id: str, finding_id: str) -> list[dict[str, Any]]:
    from services.change_review.conflict.persistence import load_groups

    groups = load_groups(db, tenant_id, session_id)
    return [g for g in groups if finding_id in {m["findingId"] for m in g.get("members") or []}]


def _load_resolutions(db, tenant_id: str, decision_run_id: str) -> list[dict[str, Any]]:
    from services.change_review.conflict_resolution.persistence import load_resolutions

    return load_resolutions(db, tenant_id, decision_run_id)


def _load_human_decisions(db, tenant_id: str, decision_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM change_review_human_decisions "
        "WHERE tenant_id=? AND decision_id=? ORDER BY sequence",
        (tenant_id, decision_id),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "action": row["action"],
            "actor_user_id": str(row["actor_user_id"]),
            "previous_decision": row["previous_decision"] or "",
            "new_decision": row["new_decision"] or "",
            "reason": row["reason"] or "",
        }
        for row in rows
    ]


def _load_reviewer_execution(db, tenant_id: str, decision: dict[str, Any]) -> dict[str, Any] | None:
    execution_id = decision.get("reviewer_execution_id")
    if not execution_id:
        return None
    row = db.execute(
        "SELECT * FROM change_review_reviewer_executions WHERE tenant_id=? AND id=?",
        (tenant_id, execution_id),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": str(row["id"]),
        "status": row["status"],
        "model": row["model"],
        "prompt_version": row["prompt_version"],
        "context_fingerprint": row["context_fingerprint"],
    }

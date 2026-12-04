"""Validation Engine（B3-05 核心编排）：确定性验证，全程无 LLM。

四层检查（各自独立、可留痕）：
1. Evidence Validator   证据真实性（文件/行号/引文/指纹）；
2. Decision Validator   裁决规则（Finding 链/Verdict/Confidence）；
3. Conflict Validator   冲突裁决合理性（成员/合并/严重度）；
4. Human Validator      人工裁决合法性（权限/前后状态）。

结果聚合规则（诚实原则）：
- 任一 FAIL -> REJECTED（确定性错误）；
- 无 FAIL 但存在 NEEDS_HUMAN 成员（冲突对称/人工挂起）-> NEEDS_HUMAN；
- 全部 PASS/WARN/SKIPPED -> SUCCEEDED（可产生 VALIDATED）；
- 引擎自身异常 -> FAILED（≠ REJECTED，可重试）。

Confidence 不豁免证据检查：证据优先于自报置信度。
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from services.change_review.reviewer.llm_models import evidence_ref_id
from services.change_review.validator import (
    conflict_validator,
    decision_validator,
    evidence_validator,
    human_validator,
    persistence,
)
from services.change_review.validator.enums import (
    CheckStatus,
    ExecutionStatus,
    FailureCode,
    RESULT_BY_STATUS,
)
from services.change_review.validator.input_builder import (
    ValidationMaterials,
    build_validation_input,
)
from services.change_review.validator.models import (
    VALIDATOR_VERSION,
    ValidationCheck,
    ValidationInput,
    ValidationResult,
)

logger = logging.getLogger("ipx.change_review.validator")

#: 触发 NEEDS_HUMAN（而非 REJECTED）的失败码：无法确定性判断的冲突类问题。
_HUMAN_NEEDED_FAILURES = {
    FailureCode.CONFLICT_MEMBERSHIP_MISMATCH,
    FailureCode.SEVERITY_UNSUPPORTED,
}


def run_validation(
    db,
    tenant_id: str,
    session_id: str,
    decision_id: str,
    *,
    validator_version: str = VALIDATOR_VERSION,
) -> dict[str, Any]:
    """执行（或复用）一次决策验证；幂等，成功后重复请求不重复写 VALIDATED。"""
    validation_input, materials = build_validation_input(db, tenant_id, session_id, decision_id)

    # --- Tx A：认领（幂等短路） ---
    run = persistence.claim_validation_run(
        db, validation_input, validator_version=validator_version
    )
    if run.get("reused") and run["status"] in (
        ExecutionStatus.SUCCEEDED,
        ExecutionStatus.REJECTED,
        ExecutionStatus.NEEDS_HUMAN,
    ):
        return {
            "status": run["status"],
            "result": run["result"],
            "reused": True,
            "validationRunId": run["id"],
        }
    if run.get("reused"):
        # 同键仍在运行中：并发输家等待有效结果，不重复执行。
        return {
            "status": run["status"],
            "result": run["result"],
            "reused": True,
            "validationRunId": run["id"],
        }
    db.commit()

    # --- 事务外：确定性检查（无 LLM、无网络） ---
    try:
        checks = execute_checks(validation_input, materials)
    except Exception as error:  # noqa: BLE001 - 验证器故障 -> FAILED（≠REJECTED）
        persistence.save_checks(
            db, tenant_id, run["id"],
            (ValidationCheck(check_code="ENGINE", status=CheckStatus.FAIL,
                             details=str(error)[:500]),),
        )
        persistence.finish_validation_run(
            db, tenant_id, run["id"], status=ExecutionStatus.FAILED, error=str(error)
        )
        db.commit()
        return {
            "status": ExecutionStatus.FAILED,
            "result": None,
            "reused": False,
            "validationRunId": run["id"],
            "error": str(error),
        }

    status, error = _aggregate(checks, materials)

    # --- Tx B：存 checks + （SUCCEEDED 时）追加 VALIDATED + 收尾 ---
    persistence.save_checks(db, tenant_id, run["id"], checks)
    validated_decision = None
    if status == ExecutionStatus.SUCCEEDED:
        validated_decision = persistence.append_validated_decision(
            db,
            tenant_id=tenant_id,
            session_id=session_id,
            decision_run_id=validation_input.decision_run_id,
            source_decision_id=decision_id,
            validation_run_id=run["id"],
            verdict=materials.proposed_decision["decision"],
            severity=materials.proposed_decision["severity"],
            confidence=materials.proposed_decision["confidence"],
            reasoning_summary=f"VALIDATED: {materials.proposed_decision['reasoning_summary']}",
            canonical_finding_id=materials.proposed_decision["canonical_finding_id"],
            evidence=_evidence_payload(materials),
        )
    persistence.finish_validation_run(db, tenant_id, run["id"], status=status, error=error)
    db.commit()
    return {
        "status": status,
        "result": RESULT_BY_STATUS.get(status),
        "reused": False,
        "validationRunId": run["id"],
        "validatedDecisionId": (validated_decision or {}).get("id"),
        "checks": [c.as_dict() for c in checks],
    }


def execute_checks(
    validation_input: ValidationInput,
    materials: ValidationMaterials,
) -> tuple[ValidationCheck, ...]:
    """四层检查纯执行（无 IO），便于单测。"""
    checks: list[ValidationCheck] = []

    # 1. Evidence：Finding 主证据 + decision evidence_snapshot 逐条核验。
    evidence_entries = _evidence_entries(materials)
    evidence_results: list[ValidationCheck] = []
    for entry in evidence_entries:
        evidence_results.extend(
            evidence_validator.validate_evidence(entry, materials.digest_files)
        )
    checks.extend(evidence_results)
    # 证据结论以本次新鲜核验为准：存储的 verification_status 不豁免复核。
    evidence_ok = any(
        c.check_code == evidence_validator.CheckCode.QUOTE_LOCATED and c.status == CheckStatus.PASS
        for c in evidence_results
    )
    has_counter = decision_validator.has_counter_evidence(evidence_entries)

    # 2. Decision：Finding 链 / Verdict 规则 / Confidence。
    checks.extend(
        decision_validator.validate_finding_exists(
            materials.finding,
            tenant_id=validation_input.tenant_id,
            session_id=validation_input.session_id,
        )
    )
    duplicate_target_valid = _duplicate_target_valid(materials)
    checks.append(
        decision_validator.validate_verdict_rule(
            materials.proposed_decision["decision"],
            evidence_ok=evidence_ok,
            has_counter_evidence=has_counter,
            duplicate_target_valid=duplicate_target_valid,
            rationale=materials.proposed_decision.get("reasoning_summary") or "",
        )
    )
    checks.append(
        decision_validator.validate_confidence(materials.proposed_decision["confidence"])
    )

    # 3. Conflict：成员完整性 / 合并目标 / 严重度裁决。
    checks.extend(_conflict_checks(materials))

    # 4. Human：人工裁决合法性（有历史才查）。
    checks.extend(_human_checks(validation_input, materials))

    return tuple(checks)


def _evidence_entries(materials: ValidationMaterials) -> list:
    from services.change_review.reviewer.models import ContextEvidence

    entries = [
        ContextEvidence(
            file_path=materials.finding.get("file_path") or "",
            start_line=materials.finding.get("start_line"),
            end_line=materials.finding.get("end_line"),
            quote=materials.finding.get("quote") or "",
            evidence_type="finding",
            source_status="VALID"
            if materials.finding.get("verification_status") == "EVIDENCE_VALID"
            else "INVALID",
        )
    ]
    import json

    raw = materials.proposed_decision.get("evidence_snapshot") or []
    if isinstance(raw, str) and raw:
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raw = []
    for index, item in enumerate(raw or []):
        if not isinstance(item, dict):
            continue
        entries.append(
            ContextEvidence(
                file_path=str(item.get("file_path") or item.get("filePath") or ""),
                start_line=item.get("start_line", item.get("startLine")),
                end_line=item.get("end_line", item.get("endLine")),
                quote=str(item.get("quote") or ""),
                evidence_type=str(item.get("evidence_type") or item.get("evidenceType") or ""),
                source_status="VALID"
                if str(item.get("validation_status") or item.get("sourceStatus") or "")
                in ("VALID", "EVIDENCE_VALID")
                else "MISSING",
            )
        )
    return entries


def _evidence_payload(materials: ValidationMaterials) -> list[dict[str, Any]]:
    return [
        {
            "file_path": entry.file_path,
            "start_line": entry.start_line,
            "end_line": entry.end_line,
            "quote": entry.quote,
            "evidence_type": entry.evidence_type,
            "validation_status": "VALID" if entry.source_status == "VALID" else "UNVERIFIED",
        }
        for entry in _evidence_entries(materials)
    ]


def _duplicate_target_valid(materials: ValidationMaterials) -> bool:
    target = materials.proposed_decision.get("canonical_finding_id")
    if not target:
        return False
    for group in materials.conflict_groups:
        if target in {m["findingId"] for m in group.get("members") or []}:
            return True
    return False


def _conflict_checks(materials: ValidationMaterials) -> list[ValidationCheck]:
    checks: list[ValidationCheck] = []
    for group in materials.conflict_groups:
        group_members = {m["findingId"] for m in group.get("members") or []}
        matching = [
            r for r in materials.conflict_resolutions
            if r.get("conflictGroupId") == group["id"]
        ]
        if not matching:
            checks.append(
                ValidationCheck(
                    check_code="CONFLICT_MEMBERSHIP",
                    status=CheckStatus.WARN,
                    details=f"冲突组 {group['id']} 尚无裁决",
                )
            )
            continue
        resolution = matching[-1]  # 最新裁决
        resolution_members = {m["findingId"] for m in resolution.get("members") or []}
        checks.append(conflict_validator.validate_membership(group_members, resolution_members))

        if resolution.get("resolution") == "duplicate_merged":
            checks.extend(
                conflict_validator.validate_duplicate_merge(
                    canonical_finding_id=resolution.get("canonicalFindingId"),
                    group_members=group_members,
                    finding_rows=_finding_rows(materials),
                )
            )
        if resolution.get("resolution") == "severity_adopted":
            member_severities = {
                m["findingId"]: m.get("suggestedSeverity") or ""
                for m in resolution.get("members") or []
            }
            checks.append(
                conflict_validator.validate_severity_adoption(
                    suggested_severity=next(
                        (m.get("suggestedSeverity") for m in resolution.get("members") or [] if m.get("suggestedSeverity")),
                        None,
                    ),
                    member_severities=member_severities,
                    valid_evidence_member=_valid_evidence_member(materials),
                )
            )
        checks.append(
            conflict_validator.validate_human_append_only(resolution, len(materials.human_decisions))
        )
    return checks


def _finding_rows(materials: ValidationMaterials) -> dict[str, dict[str, Any]]:
    return {materials.finding["id"]: materials.finding}


def _valid_evidence_member(materials: ValidationMaterials) -> str | None:
    if materials.finding.get("verification_status") == "EVIDENCE_VALID":
        return materials.finding["id"]
    return None


def _human_checks(
    validation_input: ValidationInput,
    materials: ValidationMaterials,
) -> list[ValidationCheck]:
    checks: list[ValidationCheck] = []
    for human in materials.human_decisions:
        authority = human_validator.HumanAuthority(
            user_id=human["actor_user_id"],
            tenant_id=validation_input.tenant_id,
            role="adjudicator",  # 人工裁决落库前已在 human_review 通道校验角色
        )
        checks.extend(
            human_validator.validate_human_decision(
                human["action"],
                authority=authority,
                expected_tenant_id=validation_input.tenant_id,
                reason=human.get("reason") or "",
                previous_decision=human.get("previous_decision") or "",
                current_state=materials.proposed_decision.get("decision") or "",
            )
        )
        # 四种人工情况路由：驳回 -> REJECTED 倾向；挂起 -> NEEDS_HUMAN 倾向。
        route = human_validator.route_human_action(
            human["action"], new_decision=human.get("new_decision") or ""
        )
        checks.append(
            ValidationCheck(
                check_code="HUMAN_AUTHORITY",
                status=CheckStatus.PASS if route == "continue" else CheckStatus.WARN,
                details=f"人工动作 {human['action']} -> {route}",
            )
        )
    return checks


def _aggregate(
    checks: tuple[ValidationCheck, ...],
    materials: ValidationMaterials,
) -> tuple[str, str]:
    """结果聚合：FAIL 优先，冲突类不确定项 -> NEEDS_HUMAN，全过 -> SUCCEEDED。"""
    failures = [c for c in checks if c.status == CheckStatus.FAIL]
    if failures:
        codes = {c.failure_code for c in failures if c.failure_code}
        if codes & _HUMAN_NEEDED_FAILURES:
            return (
                ExecutionStatus.NEEDS_HUMAN,
                f"冲突裁决存在不确定项：{sorted(codes)}",
            )
        return ExecutionStatus.REJECTED, f"确定性检查失败：{sorted(codes)}"

    # 无 FAIL：人工挂起（suspended 路由 WARN）存在 -> NEEDS_HUMAN。
    human_suspended = any(
        c.status == CheckStatus.WARN and "-> suspended" in (c.details or "")
        for c in checks
    )
    if human_suspended:
        return ExecutionStatus.NEEDS_HUMAN, "人工复核未决，保持挂起"

    # 冲突组尚无裁决（WARN）-> 不能确定性放行。
    conflict_pending = any(
        c.status == CheckStatus.WARN and "尚无裁决" in (c.details or "")
        for c in checks
    )
    if conflict_pending:
        return ExecutionStatus.NEEDS_HUMAN, "冲突裁决未完成，等待 B3-04 收敛"

    return ExecutionStatus.SUCCEEDED, ""

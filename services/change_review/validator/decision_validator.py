"""Decision Validator（B3-05-03）：裁决本身的规则核验。

证据有效 ≠ 决策正确。本模块核验：
1. Finding 存在链（Decision -> Finding -> Session -> Digest 同租户）；
2. Verdict 规则（五枚举各自的成立条件）；
3. Confidence 范围（证据检查优先级**高于**自报置信度）。

关键规则：REJECTED 不能仅仅因为找不到证据就成立——
找不到证据（INSUFFICIENT_EVIDENCE）和证明问题不存在（REJECTED）
是两件完全不同的事；REJECTED 需要明确反证（counter-evidence）。
"""
from __future__ import annotations

from typing import Any

from services.change_review.reviewer.models import ContextEvidence
from services.change_review.validator.enums import CheckCode, CheckStatus, FailureCode
from services.change_review.validator.models import ValidationCheck

VERDICTS = ("CONFIRMED", "REJECTED", "DUPLICATE", "NEEDS_HUMAN", "INSUFFICIENT_EVIDENCE")

#: verdict -> 规则说明（验证要求，V113 文档同源）。
VERDICT_RULES = {
    "CONFIRMED": "有效证据支持 Finding",
    "REJECTED": "有明确反证或可验证的否定依据",
    "DUPLICATE": "必须关联有效的重复 Finding",
    "NEEDS_HUMAN": "存在无法自动解决的问题",
    "INSUFFICIENT_EVIDENCE": "证据不足，不能形成确定结论",
}


def validate_finding_exists(
    finding: dict[str, Any] | None,
    *,
    tenant_id: str,
    session_id: str,
) -> list[ValidationCheck]:
    """Finding 存在且属于同租户/同会话（拒绝跨 Session 引用）。"""
    if finding is None:
        return [
            ValidationCheck(
                check_code=CheckCode.FINDING_EXISTS,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.FINDING_MISSING,
                details="Finding 不存在",
            )
        ]
    if str(finding.get("tenantId") or finding.get("tenant_id") or "") not in ("", tenant_id):
        return [
            ValidationCheck(
                check_code=CheckCode.FINDING_EXISTS,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.CROSS_TENANT_REFERENCE,
                details="Finding 不属于当前租户",
            )
        ]
    session = str(finding.get("sessionId") or finding.get("session_id") or "")
    if session and session != session_id:
        return [
            ValidationCheck(
                check_code=CheckCode.FINDING_EXISTS,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.CROSS_TENANT_REFERENCE,
                details="Finding 不属于当前审查会话",
            )
        ]
    return [
        ValidationCheck(check_code=CheckCode.FINDING_EXISTS, status=CheckStatus.PASS)
    ]


def validate_verdict_rule(
    verdict: str,
    *,
    evidence_ok: bool,
    has_counter_evidence: bool,
    duplicate_target_valid: bool,
    rationale: str = "",
) -> ValidationCheck:
    """按 verdict 词表核验成立条件。"""
    if verdict not in VERDICTS:
        return ValidationCheck(
            check_code=CheckCode.VERDICT_RULE,
            status=CheckStatus.FAIL,
            failure_code=FailureCode.VERDICT_RULE_VIOLATION,
            details=f"未知 verdict：{verdict}",
        )

    if verdict == "CONFIRMED":
        if evidence_ok:
            return ValidationCheck(check_code=CheckCode.VERDICT_RULE, status=CheckStatus.PASS)
        return ValidationCheck(
            check_code=CheckCode.VERDICT_RULE,
            status=CheckStatus.FAIL,
            failure_code=FailureCode.VERDICT_RULE_VIOLATION,
            details="CONFIRMED 要求有效证据支持；证据未通过核验",
        )

    if verdict == "REJECTED":
        # 不能仅因找不到证据就否定 Finding；必须有明确反证。
        if has_counter_evidence:
            return ValidationCheck(check_code=CheckCode.VERDICT_RULE, status=CheckStatus.PASS)
        return ValidationCheck(
            check_code=CheckCode.VERDICT_RULE,
            status=CheckStatus.FAIL,
            failure_code=FailureCode.VERDICT_RULE_VIOLATION,
            details="REJECTED 需要明确反证；证据缺失应为 INSUFFICIENT_EVIDENCE",
        )

    if verdict == "DUPLICATE":
        if duplicate_target_valid:
            return ValidationCheck(check_code=CheckCode.VERDICT_RULE, status=CheckStatus.PASS)
        return ValidationCheck(
            check_code=CheckCode.VERDICT_RULE,
            status=CheckStatus.FAIL,
            failure_code=FailureCode.DUPLICATE_TARGET_INVALID,
            details="DUPLICATE 必须关联有效的重复 Finding",
        )

    if verdict == "NEEDS_HUMAN":
        if rationale.strip():
            return ValidationCheck(check_code=CheckCode.VERDICT_RULE, status=CheckStatus.PASS)
        return ValidationCheck(
            check_code=CheckCode.VERDICT_RULE,
            status=CheckStatus.WARN,
            failure_code="",
            details="NEEDS_HUMAN 未给出理由（可接受但建议补充）",
        )

    # INSUFFICIENT_EVIDENCE：证据不足即可成立，与 REJECTED 严格区分。
    return ValidationCheck(check_code=CheckCode.VERDICT_RULE, status=CheckStatus.PASS)


def validate_confidence(confidence: float | None) -> ValidationCheck:
    """Confidence ∈ [0,1]；范围非法即失败。

    高置信度**不**豁免证据检查——本检查与证据检查并列，证据优先。
    """
    if confidence is None:
        return ValidationCheck(
            check_code=CheckCode.CONFIDENCE_RANGE,
            status=CheckStatus.SKIPPED,
            details="未提供 confidence",
        )
    if 0.0 <= float(confidence) <= 1.0:
        return ValidationCheck(check_code=CheckCode.CONFIDENCE_RANGE, status=CheckStatus.PASS)
    return ValidationCheck(
        check_code=CheckCode.CONFIDENCE_RANGE,
        status=CheckStatus.FAIL,
        failure_code=FailureCode.CONFIDENCE_OUT_OF_RANGE,
        details=f"confidence 超出 [0,1]：{confidence}",
    )


def has_counter_evidence(evidence_entries: list[ContextEvidence]) -> bool:
    """明确反证 = 证据带 counter 标记且定位为 VALID。

    模型自报 ``counterClaim=True`` 不算数，必须有可核验证据支撑。
    """
    for entry in evidence_entries:
        if entry.evidence_type == "counter" and entry.source_status == "VALID":
            return True
    return False


def evidence_supported(evidence_entries: list[ContextEvidence]) -> bool:
    """有效证据 = 至少一条证据 source_status 为 VALID。"""
    return any(entry.source_status == "VALID" for entry in evidence_entries)

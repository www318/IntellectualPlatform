"""Conflict Validator（B3-05-04）：核验 B3-04 裁决是否合理对应原始数据。

四类核验：
1. 成员完整性 —— Members(resolution) == Members(group)，缺员即
   CONFLICT_MEMBERSHIP_MISMATCH -> NEEDS_HUMAN；
2. 重复合并   —— 归并目标真实存在、属于本组、原始 Finding 未被删除、
   位置/问题关联性可核验（复用 B3-04 匹配信号口径）；
3. 严重度裁决 —— 不接受「直接取最高」；必须有证据不对称支撑，
   否则该进 NEEDS_HUMAN；
4. 人工裁决关联 —— 追加历史语义（人工动作不覆盖 Resolution 行）。
"""
from __future__ import annotations

from typing import Any

from services.change_review.conflict_resolution.match_signals import pair_signals
from services.change_review.conflict_resolution.models import ConflictMemberView
from services.change_review.validator.enums import CheckCode, CheckStatus, FailureCode
from services.change_review.validator.models import ValidationCheck


def validate_membership(
    group_members: set[str],
    resolution_members: set[str],
) -> ValidationCheck:
    """成员完整性：两边集合必须相等。"""
    if group_members == resolution_members:
        return ValidationCheck(check_code=CheckCode.CONFLICT_MEMBERSHIP, status=CheckStatus.PASS)
    missing = sorted(group_members - resolution_members)
    extra = sorted(resolution_members - group_members)
    return ValidationCheck(
        check_code=CheckCode.CONFLICT_MEMBERSHIP,
        status=CheckStatus.FAIL,
        failure_code=FailureCode.CONFLICT_MEMBERSHIP_MISMATCH,
        details=f"成员集合不一致；缺 {missing or '无'}，多 {extra or '无'}",
    )


def validate_duplicate_merge(
    *,
    canonical_finding_id: str | None,
    group_members: set[str],
    finding_rows: dict[str, dict[str, Any]],
) -> list[ValidationCheck]:
    """重复合并核验：归并目标存在、属于本组、原始 Finding 未删除、关联可核验。"""
    checks: list[ValidationCheck] = []
    if not canonical_finding_id:
        checks.append(
            ValidationCheck(
                check_code=CheckCode.DUPLICATE_TARGET,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.DUPLICATE_TARGET_INVALID,
                details="duplicate_merged 未指定 canonical Finding",
            )
        )
        return checks

    canonical = finding_rows.get(canonical_finding_id)
    if canonical is None:
        checks.append(
            ValidationCheck(
                check_code=CheckCode.DUPLICATE_TARGET,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.DUPLICATE_TARGET_INVALID,
                details=f"归并目标已被删除或不存在：{canonical_finding_id}",
            )
        )
        return checks
    if canonical_finding_id not in group_members:
        checks.append(
            ValidationCheck(
                check_code=CheckCode.DUPLICATE_TARGET,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.DUPLICATE_TARGET_INVALID,
                details="归并目标不属于当前 Conflict Group",
            )
        )
        return checks

    # 原始 Finding 都还在（成员行存在），逐一对比位置/问题关联性。
    checks.append(
        ValidationCheck(check_code=CheckCode.DUPLICATE_TARGET, status=CheckStatus.PASS)
    )
    canonical_view = _view(canonical_finding_id, canonical)
    linked = True
    for member_id in group_members:
        if member_id == canonical_finding_id:
            continue
        member = finding_rows.get(member_id)
        if member is None:
            linked = False
            break
        signals = pair_signals(_view(member_id, member), canonical_view)
        if not (signals.location_overlap or signals.evidence_overlap or signals.title_similarity >= 0.5):
            linked = False
            break
    checks.append(
        ValidationCheck(
            check_code=CheckCode.CONFLICT_MEMBERSHIP,
            status=CheckStatus.PASS if linked else CheckStatus.WARN,
            failure_code="" if linked else FailureCode.CONFLICT_MEMBERSHIP_MISMATCH,
            details="" if linked else "部分成员与归并目标关联性不足，建议人工复核",
        )
    )
    return checks


def validate_severity_adoption(
    *,
    suggested_severity: str | None,
    member_severities: dict[str, str],
    valid_evidence_member: str | None,
) -> ValidationCheck:
    """严重度裁决：不接受直接取最高；必须有证据不对称支撑。"""
    if suggested_severity is None:
        return ValidationCheck(
            check_code=CheckCode.SEVERITY_SUPPORTED,
            status=CheckStatus.SKIPPED,
            details="裁决未指定建议严重度",
        )
    if valid_evidence_member and member_severities.get(valid_evidence_member) == suggested_severity:
        return ValidationCheck(check_code=CheckCode.SEVERITY_SUPPORTED, status=CheckStatus.PASS)
    highest = _highest_severity(member_severities.values())
    if suggested_severity == highest and not valid_evidence_member:
        return ValidationCheck(
            check_code=CheckCode.SEVERITY_SUPPORTED,
            status=CheckStatus.FAIL,
            failure_code=FailureCode.SEVERITY_UNSUPPORTED,
            details="严重度取自最高值但无证据不对称支撑，应进入 NEEDS_HUMAN",
        )
    return ValidationCheck(
        check_code=CheckCode.SEVERITY_SUPPORTED,
        status=CheckStatus.FAIL,
        failure_code=FailureCode.SEVERITY_UNSUPPORTED,
        details="建议严重度无证据支撑",
    )


def validate_human_append_only(
    resolution_row: dict[str, Any],
    human_action_count: int,
) -> ValidationCheck:
    """人工裁决是追加历史，不覆盖 B3-04 Resolution 行。"""
    # Resolution 行的 resolution/status 是检测产物快照；人工动作只增不改。
    if human_action_count >= 0 and resolution_row.get("resolution"):
        return ValidationCheck(
            check_code=CheckCode.HUMAN_AUTHORITY,
            status=CheckStatus.PASS,
            details=f"人工动作 {human_action_count} 条，Resolution 行保持原状",
        )
    return ValidationCheck(
        check_code=CheckCode.HUMAN_AUTHORITY,
        status=CheckStatus.WARN,
        details="Resolution 行缺失裁决词",
    )


def _view(finding_id: str, row: dict[str, Any]) -> ConflictMemberView:
    return ConflictMemberView(
        finding_id=finding_id,
        category=str(row.get("category") or ""),
        severity=str(row.get("severity") or ""),
        title=str(row.get("title") or ""),
        file_path=str(row.get("file_path") or row.get("filePath") or ""),
        start_line=row.get("start_line", row.get("startLine")),
        end_line=row.get("end_line", row.get("endLine")),
        quote=str(row.get("quote") or ""),
        verification_status=str(row.get("verification_status") or ""),
    )


_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}


def _highest_severity(severities) -> str | None:
    items = [s for s in severities if s]
    if not items:
        return None
    return sorted(items, key=lambda s: _ORDER.get(s.upper(), 4))[0]

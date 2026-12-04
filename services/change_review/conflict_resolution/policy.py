"""裁决策略（B3-04-04）：确定性映射到既有 DecisionType 枚举。

诚实原则：不能证明 ≠ 证伪。
- DUPLICATE     —— 同根因合并：确定性选 canonical，其余成员建议 DUPLICATE；
- severity_adopted —— 唯一 VALID 证据方的严重度胜出；证据对称则放弃；
- evidence_arbitrated —— 证据不对称可裁决（VALID 方保留建议，INVALID 方
  建议 INSUFFICIENT_EVIDENCE）；对称则放弃；
- needs_human   —— 语义无法确定时的诚实出口。

REJECTED 不由 Resolver 产出（证伪是语义判断）：Reviewer / 人工的
REJECTED 建议原样传递，不覆盖。
verdict 只取 B3-01 DecisionType 五枚举，不扩展。
"""
from __future__ import annotations

from typing import Any

from services.change_review.conflict_resolution.match_signals import consensus_signals
from services.change_review.conflict_resolution.models import (
    ConflictCase,
    ConflictMemberView,
    ResolvedMember,
    ResolutionOutcome,
    ResolutionStatus,
)

#: 冻结事实里的证据验证状态 -> 权重（VALID 最可信）。
_EVIDENCE_RANK = {
    "EVIDENCE_VALID": 0,
    "EVIDENCE_INVALID": 2,
    "": 1,
}

_SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}


def _canonical_key(member: ConflictMemberView) -> tuple:
    """确定性 canonical 排序键（越小越优先）。

    证据可信度 -> 严重度 -> Reviewer 建议 CONFIRMED 优先 -> finding_id。
    """
    return (
        _EVIDENCE_RANK.get(member.verification_status.upper(), 1),
        _SEVERITY_RANK.get(member.severity.upper(), 4),
        0 if member.proposed_verdict == "CONFIRMED" else 1,
        member.finding_id,
    )


def _pick_canonical(case: ConflictCase) -> ConflictMemberView | None:
    if not case.members:
        return None
    return sorted(case.members, key=_canonical_key)[0]


def _evidence_asymmetry(case: ConflictCase) -> tuple[ConflictMemberView | None, bool]:
    """返回 (证据最强成员, 是否不对称)。

    不对称 = 成员证据验证状态不同且存在唯一 EVIDENCE_VALID 方。
    """
    ranks = [(_EVIDENCE_RANK.get(m.verification_status.upper(), 1), m) for m in case.members]
    valid = [m for rank, m in ranks if rank == 0]
    if len(valid) == 1 and len(case.members) > 1:
        return valid[0], True
    return None, False


def _evidence_snapshot_of(member: ConflictMemberView) -> dict[str, Any]:
    return {
        "findingId": member.finding_id,
        "filePath": member.file_path,
        "quote": member.quote,
        "verificationStatus": member.verification_status,
    }


def decide(case: ConflictCase) -> ResolutionOutcome:
    """对一个冲突案例产出裁决建议（纯函数，确定性）。"""
    method = {
        "DUPLICATE": _decide_duplicate,
        "SEVERITY_CONFLICT": _decide_severity,
        "VERDICT_CONFLICT": _decide_evidence_backed,
        "EVIDENCE_CONFLICT": _decide_evidence_backed,
        "CATEGORY_CONFLICT": _decide_needs_human,
    }.get(case.conflict_type, _decide_needs_human)
    outcome = method(case)
    outcome.conflict_group_id = case.conflict_group_id
    outcome.conflict_type = case.conflict_type
    outcome.evidence_snapshot = [
        _evidence_snapshot_of(member) for member in case.members
    ]
    return outcome


def _decide_duplicate(case: ConflictCase) -> ResolutionOutcome:
    canonical = _pick_canonical(case)
    assert canonical is not None
    members: list[ResolvedMember] = []
    for member in case.members:
        if member.finding_id == canonical.finding_id:
            verdict = member.proposed_verdict or (
                "CONFIRMED" if member.verification_status == "EVIDENCE_VALID" else "NEEDS_HUMAN"
            )
            members.append(
                ResolvedMember(
                    finding_id=member.finding_id,
                    suggested_verdict=verdict,
                    suggested_severity=None,
                    reason=f"canonical 保留（证据/严重度/建议排序胜出）；原建议 {member.proposed_verdict or '无'}",
                )
            )
        else:
            members.append(
                ResolvedMember(
                    finding_id=member.finding_id,
                    suggested_verdict="DUPLICATE",
                    suggested_severity=None,
                    reason=f"与 canonical {canonical.finding_id} 同根因，建议合并",
                )
            )
    return ResolutionOutcome(
        resolution="duplicate_merged",
        status=ResolutionStatus.RESOLVED,
        canonical_finding_id=canonical.finding_id,
        rationale=(
            f"DUPLICATE 组确定性合并：canonical={canonical.finding_id}"
            f"（证据 {canonical.verification_status or '未验证'} / 严重度 {canonical.severity}）；"
            f"信号：{consensus_signals(case).as_dict()}"
        ),
        members=members,
    )


def _decide_severity(case: ConflictCase) -> ResolutionOutcome:
    winner, asymmetric = _evidence_asymmetry(case)
    if asymmetric and winner is not None:
        members = [
            ResolvedMember(
                finding_id=member.finding_id,
                suggested_verdict=member.proposed_verdict or None,
                suggested_severity=winner.severity,
                reason=(
                    f"证据不对称：{winner.finding_id} 为 EVIDENCE_VALID，"
                    f"严重度取其 {winner.severity}"
                ),
            )
            for member in case.members
        ]
        return ResolutionOutcome(
            resolution="severity_adopted",
            status=ResolutionStatus.RESOLVED,
            canonical_finding_id=winner.finding_id,
            rationale=(
                f"SEVERITY_CONFLICT 证据不对称裁决：{winner.finding_id} 证据有效，"
                f"统一严重度 {winner.severity}；原跨度 "
                f"{consensus_signals(case).severity_gap} 级"
            ),
            members=members,
        )
    return _decide_needs_human(
        case,
        reason="严重度冲突且证据对称，不能确定哪方严重度正确",
    )


def _decide_evidence_backed(case: ConflictCase) -> ResolutionOutcome:
    winner, asymmetric = _evidence_asymmetry(case)
    if asymmetric and winner is not None:
        members: list[ResolvedMember] = []
        for member in case.members:
            if member.finding_id == winner.finding_id:
                verdict = member.proposed_verdict or (
                    "CONFIRMED" if member.verification_status == "EVIDENCE_VALID" else "NEEDS_HUMAN"
                )
                members.append(
                    ResolvedMember(
                        finding_id=member.finding_id,
                        suggested_verdict=verdict,
                        suggested_severity=None,
                        reason="证据有效方，保留 Reviewer 建议",
                    )
                )
            else:
                members.append(
                    ResolvedMember(
                        finding_id=member.finding_id,
                        suggested_verdict="INSUFFICIENT_EVIDENCE",
                        suggested_severity=None,
                        reason=f"证据未能在 Diff 快照定位（{member.verification_status or '未验证'}）",
                    )
                )
        return ResolutionOutcome(
            resolution="evidence_arbitrated",
            status=ResolutionStatus.RESOLVED,
            canonical_finding_id=winner.finding_id,
            rationale=(
                f"{case.conflict_type} 证据交叉验证裁决：{winner.finding_id} 证据可定位，"
                f"其余成员证据不足"
            ),
            members=members,
        )
    return _decide_needs_human(
        case,
        reason="证据对称（同为有效或同为不足），无法确定性裁决",
    )


def _decide_needs_human(case: ConflictCase, *, reason: str = "") -> ResolutionOutcome:
    text = reason or "冲突需语义判断，确定性策略不越权裁决"
    members = [
        ResolvedMember(
            finding_id=member.finding_id,
            suggested_verdict="NEEDS_HUMAN",
            suggested_severity=None,
            reason=text,
        )
        for member in case.members
    ]
    return ResolutionOutcome(
        resolution="needs_human",
        status=ResolutionStatus.NEEDS_HUMAN,
        canonical_finding_id=None,
        rationale=f"{case.conflict_type}：{text}；信号：{consensus_signals(case).as_dict()}",
        members=members,
    )

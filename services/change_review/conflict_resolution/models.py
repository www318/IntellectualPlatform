"""冲突上下文统一模型（B3-04-01）。

把散落三处的数据统一进一个「冲突案例」视图：
- Conflict Group（V104 检测产物：类型/成员/角色/canonical）；
- Finding（原始冻结事实：严重度/类别/定位/引文/证据验证状态）；
- PROPOSED Decisions（B3-03 Reviewer 建议：verdict/confidence/rationale）。

匹配信号（B3-04-02）与裁决产物（B3-04-03~05）一并建模。
只读输入一律不改写：案例视图持有引用，不持有写路径。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

#: 冲突裁决策略版本；策略变化必须递增，幂等键随之变化。
RESOLVER_VERSION = "conflict-resolver-v1"

#: resolution 词表（V111 CHECK 约束同步）。
RESOLUTION_OUTCOMES = (
    "duplicate_merged",
    "severity_adopted",
    "evidence_arbitrated",
    "needs_human",
)


class ResolutionStatus:
    RESOLVED = "RESOLVED"
    NEEDS_HUMAN = "NEEDS_HUMAN"


@dataclass
class MatchSignals:
    """成员两两之间的确定性匹配信号（B3-04-02）。

    全部是可复算的客观信号，不含语义猜测：
    - title_similarity   词面 Jaccard（复用 conflict.matcher）；
    - location_overlap   文件相同 + 行区间重叠；
    - category_match     类别一致；
    - severity_gap       严重度跨度（0-4）；
    - evidence_overlap   引文交叉验证：互为子串/相同定位记重合；
    - verdict_agreement  Reviewer 建议一致（无建议视为不一致）。
    """

    title_similarity: float = 0.0
    location_overlap: bool = False
    category_match: bool = False
    severity_gap: int = 0
    evidence_overlap: bool = False
    verdict_agreement: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "titleSimilarity": self.title_similarity,
            "locationOverlap": self.location_overlap,
            "categoryMatch": self.category_match,
            "severityGap": self.severity_gap,
            "evidenceOverlap": self.evidence_overlap,
            "verdictAgreement": self.verdict_agreement,
        }


@dataclass
class ConflictMemberView:
    """单个成员 Finding 的统一只读视图。"""

    finding_id: str = ""
    role: str = "member"  # lead / member / disputed（V104 检测产物）
    # 冻结事实（change_review_findings 原样引用）
    category: str = ""
    severity: str = ""
    title: str = ""
    file_path: str = ""
    start_line: int | None = None
    end_line: int | None = None
    quote: str = ""
    verification_status: str = ""  # EVIDENCE_VALID / EVIDENCE_INVALID
    source_agent_id: str | None = None
    # B3-03 Reviewer 建议（stage='PROPOSED'，只读）
    proposed_verdict: str = ""
    proposed_confidence: float | None = None
    proposed_decision_id: str = ""
    proposed_rationale: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "findingId": self.finding_id,
            "role": self.role,
            "category": self.category,
            "severity": self.severity,
            "title": self.title,
            "filePath": self.file_path,
            "startLine": self.start_line,
            "endLine": self.end_line,
            "quote": self.quote,
            "verificationStatus": self.verification_status,
            "sourceAgentId": self.source_agent_id,
            "proposedVerdict": self.proposed_verdict,
            "proposedConfidence": self.proposed_confidence,
        }


@dataclass
class ConflictCase:
    """一个冲突组的完整裁决上下文。"""

    conflict_group_id: str = ""
    session_id: str = ""
    decision_run_id: str = ""
    conflict_type: str = ""
    canonical_finding_id: str | None = None  # V104 检测期建议，仅参考
    members: list[ConflictMemberView] = field(default_factory=list)
    pairwise_signals: list[MatchSignals] = field(default_factory=list)

    def member(self, finding_id: str) -> ConflictMemberView | None:
        for item in self.members:
            if item.finding_id == finding_id:
                return item
        return None

    def input_fingerprint(self) -> str:
        """案例输入指纹：进入幂等键，成员/建议/信号变化都会改变它。"""
        payload = {
            "conflictGroupId": self.conflict_group_id,
            "conflictType": self.conflict_type,
            "members": [
                {
                    "findingId": m.finding_id,
                    "role": m.role,
                    "severity": m.severity,
                    "category": m.category,
                    "verificationStatus": m.verification_status,
                    "proposedVerdict": m.proposed_verdict,
                    "proposedConfidence": m.proposed_confidence,
                }
                for m in sorted(self.members, key=lambda item: item.finding_id)
            ],
            "signals": [s.as_dict() for s in self.pairwise_signals],
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()


@dataclass
class ResolvedMember:
    """裁决对单个成员 Finding 的建议。"""

    finding_id: str = ""
    suggested_verdict: str | None = None  # DecisionType 五枚举；None = 不表态
    suggested_severity: str | None = None  # None = 保持原严重度
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "findingId": self.finding_id,
            "suggestedVerdict": self.suggested_verdict,
            "suggestedSeverity": self.suggested_severity,
            "reason": self.reason,
        }


@dataclass
class ResolutionOutcome:
    """一个冲突组的裁决产物（追加式存入 change_review_conflict_resolutions）。"""

    conflict_group_id: str = ""
    conflict_type: str = ""
    resolution: str = "needs_human"  # RESOLUTION_OUTCOMES 之一
    status: str = ResolutionStatus.RESOLVED
    canonical_finding_id: str | None = None
    rationale: str = ""
    evidence_snapshot: list[dict[str, Any]] = field(default_factory=list)
    members: list[ResolvedMember] = field(default_factory=list)
    resolver_version: str = RESOLVER_VERSION

    def as_dict(self) -> dict[str, Any]:
        return {
            "conflictGroupId": self.conflict_group_id,
            "conflictType": self.conflict_type,
            "resolution": self.resolution,
            "status": self.status,
            "canonicalFindingId": self.canonical_finding_id,
            "rationale": self.rationale,
            "evidenceSnapshot": list(self.evidence_snapshot),
            "members": [item.as_dict() for item in self.members],
            "resolverVersion": self.resolver_version,
        }


def resolution_request_hash(
    case: ConflictCase,
    *,
    resolver_version: str = RESOLVER_VERSION,
) -> str:
    """执行幂等键：run + group + 成员内容 + 建议 + 版本。

    同输入重试复用原裁决；输入变化（建议变化/成员变化/版本变化）
    产生新 hash -> 追加新行，旧裁决保留。
    """
    payload = {
        "decisionRunId": case.decision_run_id,
        "inputFingerprint": case.input_fingerprint(),
        "resolverVersion": resolver_version,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

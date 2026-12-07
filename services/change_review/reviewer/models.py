"""Reviewer 决策领域模型。

三类数据严格分层，绝不互相覆盖：
- ``ReviewerDecision``  —— Reviewer Agent 的裁决，追加式；
- ``HumanDecision``     —— 人工裁决，追加式，优先于 Reviewer；
- 原始 Finding          —— 保存在 change_review_findings，永不被裁决改写。
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any


class DecisionStatus(str, enum.Enum):
    """一次 Reviewer 执行的状态。"""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class DecisionType(str, enum.Enum):
    """Reviewer 对单个 Finding 的裁决。"""

    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    DUPLICATE = "DUPLICATE"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class EvidenceStatus(str, enum.Enum):
    VALID = "VALID"
    INVALID = "INVALID"
    PARTIAL = "PARTIAL"
    UNVERIFIED = "UNVERIFIED"


#: 允许人工裁决写入的动作。
#:
#: B3-08 扩展：Human Review 的正式裁决词表（ACCEPT / REQUEST_REVISION）与既有
#: 复核动作并存。Validator 的 HUMAN_AUTHORITY 校验据此识别人工裁决，避免
#: 绕过验证流程直接改 DecisionStage。
HUMAN_ACTIONS = {
    "OVERRIDE",
    "CONFIRM",
    "REJECT",
    "ESCALATE",
    "NOTE",
    "ACCEPT",
    "REQUEST_REVISION",
}


@dataclass
class ReviewerEvidence:
    """裁决引用的证据；是否支持结论由 Reviewer/人工判断。"""

    file_path: str = ""
    start_line: int | None = None
    end_line: int | None = None
    quote: str = ""
    evidence_type: str = ""
    validation_status: str = EvidenceStatus.UNVERIFIED.value


@dataclass
class ReviewerDecision:
    """Reviewer 对某个 Finding 的一次裁决。"""

    id: str = ""
    tenant_id: str = ""
    session_id: str = ""
    decision_run_id: str = ""
    finding_id: str = ""
    decision: str = DecisionType.NEEDS_HUMAN.value
    severity: str | None = None
    confidence: float | None = None
    root_cause: str = ""
    reasoning_summary: str = ""
    canonical_finding_id: str | None = None
    evidence: list[ReviewerEvidence] = field(default_factory=list)
    created_at: str = ""


@dataclass
class HumanDecision:
    """人工对某条 Reviewer 裁决的追加式裁决。"""

    id: str = ""
    tenant_id: str = ""
    decision_id: str = ""
    actor_user_id: str = ""
    action: str = ""
    previous_decision: str = ""
    new_decision: str = ""
    reason: str = ""
    resolution_id: str | None = None
    created_at: str = ""


@dataclass
class ReviewerDecisionRun:
    """一次 Reviewer 执行记录，承载幂等指纹与执行身份。"""

    id: str = ""
    tenant_id: str = ""
    session_id: str = ""
    reviewer_agent_version_id: str | None = None
    execution_run_id: str | None = None
    logical_execution_id: str = ""
    input_fingerprint: str = ""
    configuration_hash: str = ""
    status: str = DecisionStatus.QUEUED.value
    total_findings: int = 0
    confirmed_count: int = 0
    rejected_count: int = 0
    needs_human_count: int = 0
    started_at: str = ""
    completed_at: str = ""
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "sessionId": self.session_id,
            "reviewerAgentVersionId": self.reviewer_agent_version_id,
            "executionRunId": self.execution_run_id,
            "logicalExecutionId": self.logical_execution_id,
            "inputFingerprint": self.input_fingerprint,
            "configurationHash": self.configuration_hash,
            "status": self.status,
            "totalFindings": self.total_findings,
            "confirmedCount": self.confirmed_count,
            "rejectedCount": self.rejected_count,
            "needsHumanCount": self.needs_human_count,
            "createdAt": self.created_at,
        }


# ---------------------------------------------------------------------------
# B3-02：Reviewer 输入上下文模型。
#
# 上下文是构建一次、之后只读的不可变快照：Finding 归一化视图、冲突组、
# 证据链、Diff 摘录。Evidence 与结论严格分离——证据只陈述「快照里能定位到
# 什么」，结论由 Reviewer（B3-03+）给出，本层不做任何语义裁决。
# ---------------------------------------------------------------------------

class SourceStatus(str, enum.Enum):
    """证据链在不可变 Diff 快照中的定位状态（上下文视角，独立于验证词表）。"""

    VALID = "VALID"
    PARTIALLY_VALID = "PARTIALLY_VALID"
    INVALID = "INVALID"
    MISSING = "MISSING"


#: 优先级排序时视为「证据存疑、需要 Reviewer 优先复核」的状态。
UNTRUSTED_SOURCE_STATUSES = {SourceStatus.MISSING.value, SourceStatus.INVALID.value}


@dataclass
class ContextEvidence:
    """上下文中的单条证据：结论之外的客观定位信息。"""

    file_path: str = ""
    start_line: int | None = None
    end_line: int | None = None
    quote: str = ""
    evidence_type: str = ""
    source_status: str = SourceStatus.MISSING.value
    # 摘录在 diff_excerpts 中的下标；-1 表示没有关联摘录。
    excerpt_index: int = -1


@dataclass
class ReviewerFinding:
    """进入 Reviewer 的单个 Finding 归一化视图。"""

    finding_id: str = ""
    session_id: str = ""
    source_agent_id: str | None = None
    source_agent_role: str = ""
    finding_key: str = ""
    canonical_finding_id: str | None = None
    category: str = ""
    severity: str = ""
    title: str = ""
    description: str = ""
    file_path: str = ""
    start_line: int | None = None
    end_line: int | None = None
    quote: str = ""
    confidence: float = 0.0
    verification_status: str = ""
    reasoning: str = ""
    recommendation: str = ""
    status: str = ""
    version: int = 1
    source_status: str = SourceStatus.MISSING.value
    evidence: list[ContextEvidence] = field(default_factory=list)
    # finding.evidence JSONB 的原始结构（{file,start_line,end_line,quote,status}），
    # 归一化阶段据此生成 ContextEvidence，不在装载阶段改写。
    evidence_raw: dict[str, Any] = field(default_factory=dict)
    conflict_group_ids: list[str] = field(default_factory=list)


@dataclass
class ReviewerConflict:
    """冲突组的上下文视图；同一对 Finding 的多个冲突组各自保留。"""

    conflict_group_id: str = ""
    conflict_type: str = ""
    status: str = ""
    resolution: str = ""
    resolution_reason: str = ""
    canonical_finding_id: str | None = None
    members: list[dict[str, str]] = field(default_factory=list)


@dataclass
class ContextDiffExcerpt:
    """从不可变 Diff 快照摘出的定位片段；行内容只读引用，不做改写。"""

    file_path: str = ""
    start_line: int | None = None
    end_line: int | None = None
    lines: list[str] = field(default_factory=list)
    truncated: bool = False


@dataclass
class OmittedFinding:
    """因 Token 预算被裁剪的 Finding；显式记录，不允许静默丢失。"""

    finding_id: str = ""
    finding_key: str = ""
    severity: str = ""
    omission_reason: str = "TOKEN_BUDGET_EXCEEDED"


@dataclass
class ReviewerContext:
    """一次 Reviewer 输入上下文（不可变快照的内存形态）。"""

    session_id: str = ""
    decision_run_id: str = ""
    digest_id: str = ""
    findings: list[ReviewerFinding] = field(default_factory=list)
    conflicts: list[ReviewerConflict] = field(default_factory=list)
    agents: list[dict[str, Any]] = field(default_factory=list)
    diff_excerpts: list[ContextDiffExcerpt] = field(default_factory=list)
    omitted_findings: list[OmittedFinding] = field(default_factory=list)
    # Token 预算执行结果：estimated_tokens 只驱动裁剪，不参与计费。
    budget_limit_tokens: int = 0
    estimated_tokens: int = 0
    included: bool = True

    def as_dict(self) -> dict[str, Any]:
        """不含时间戳与随机 UUID 的规范结构，供序列化与指纹使用。"""
        return {
            "sessionId": self.session_id,
            "decisionRunId": self.decision_run_id,
            "digestId": self.digest_id,
            "findings": [
                {
                    "findingId": f.finding_id,
                    "findingKey": f.finding_key,
                    "canonicalFindingId": f.canonical_finding_id,
                    "sourceAgentId": f.source_agent_id,
                    "sourceAgentRole": f.source_agent_role,
                    "category": f.category,
                    "severity": f.severity,
                    "title": f.title,
                    "description": f.description,
                    "filePath": f.file_path,
                    "startLine": f.start_line,
                    "endLine": f.end_line,
                    "quote": f.quote,
                    "confidence": f.confidence,
                    "verificationStatus": f.verification_status,
                    "reasoning": f.reasoning,
                    "recommendation": f.recommendation,
                    "status": f.status,
                    "version": f.version,
                    "sourceStatus": f.source_status,
                    "evidence": [
                        {
                            "filePath": e.file_path,
                            "startLine": e.start_line,
                            "endLine": e.end_line,
                            "quote": e.quote,
                            "evidenceType": e.evidence_type,
                            "sourceStatus": e.source_status,
                            "excerptIndex": e.excerpt_index,
                        }
                        for e in f.evidence
                    ],
                    "conflictGroupIds": list(f.conflict_group_ids),
                }
                for f in self.findings
            ],
            "conflicts": [
                {
                    "conflictGroupId": c.conflict_group_id,
                    "conflictType": c.conflict_type,
                    "status": c.status,
                    "resolution": c.resolution,
                    "resolutionReason": c.resolution_reason,
                    "canonicalFindingId": c.canonical_finding_id,
                    "members": [dict(member) for member in c.members],
                }
                for c in self.conflicts
            ],
            "agents": [dict(agent) for agent in self.agents],
            "diffExcerpts": [
                {
                    "filePath": d.file_path,
                    "startLine": d.start_line,
                    "endLine": d.end_line,
                    "lines": list(d.lines),
                    "truncated": d.truncated,
                }
                for d in self.diff_excerpts
            ],
            "omittedFindings": [
                {
                    "findingId": o.finding_id,
                    "findingKey": o.finding_key,
                    "severity": o.severity,
                    "omissionReason": o.omission_reason,
                }
                for o in self.omitted_findings
            ],
            "budgetLimitTokens": self.budget_limit_tokens,
            "estimatedTokens": self.estimated_tokens,
            "included": self.included,
        }

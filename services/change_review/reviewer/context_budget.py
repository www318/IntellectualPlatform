"""Token 预算裁剪：确定性优先级 + 显式省略记录。

优先级（B3-02-07，先到先保留）：
1. 证据存疑（source_status 为 MISSING/INVALID）——必须让 Reviewer 先看到；
2. CRITICAL → HIGH；
3. 跨 Agent 佐证（同一 finding_key 有多个来源 Agent）；
4. 冲突中（任一冲突组成员）；
5. MEDIUM → LOW/其他。

预算用 ``estimate_tokens`` 估算（宁高勿低），只驱动裁剪与 ``TOKEN_BUDGET_EXCEEDED``
省略记录；真实计费以调用方 usage 为准，本层不出成本数字。
"""
from __future__ import annotations

from services.context_engine.bundle import estimate_tokens
from services.change_review.reviewer.models import (
    OmittedFinding,
    ReviewerContext,
    ReviewerFinding,
    UNTRUSTED_SOURCE_STATUSES,
)

SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}


def apply_budget(context: ReviewerContext, *, budget_tokens: int) -> ReviewerContext:
    """按优先级把 Finding 塞进预算；放不下的显式记为 TOKEN_BUDGET_EXCEEDED。"""
    context.budget_limit_tokens = budget_tokens
    if budget_tokens <= 0:
        # 无预算约束：全部保留，仍计算估算值供展示。
        context.estimated_tokens = _estimate(context.findings, context.conflicts)
        return context

    ordered = sorted(context.findings, key=lambda f: _priority_key(f, context))
    kept: list[ReviewerFinding] = []
    omitted: list[OmittedFinding] = []
    used = _base_tokens(context)
    for finding in ordered:
        cost = _finding_tokens(finding)
        if used + cost <= budget_tokens:
            kept.append(finding)
            used += cost
        else:
            omitted.append(
                OmittedFinding(
                    finding_id=finding.finding_id,
                    finding_key=finding.finding_key,
                    severity=finding.severity,
                    omission_reason="TOKEN_BUDGET_EXCEEDED",
                )
            )
    # 输出顺序保持确定性：按优先级排列，裁剪结果可复现。
    context.findings = kept
    context.omitted_findings = omitted
    context.estimated_tokens = used
    context.included = not omitted
    return context


def _priority_key(finding: ReviewerFinding, context: ReviewerContext) -> tuple:
    untrusted = 0 if finding.source_status in UNTRUSTED_SOURCE_STATUSES else 1
    severity = SEVERITY_RANK.get(finding.severity, 5)
    multi_agent = 0 if _has_cross_agent_support(finding, context) else 1
    conflicted = 0 if finding.conflict_group_ids else 1
    return (untrusted, severity, multi_agent, conflicted, finding.finding_key, finding.finding_id)


def _has_cross_agent_support(finding: ReviewerFinding, context: ReviewerContext) -> bool:
    agents = {
        f.source_agent_id
        for f in context.findings
        if f.finding_key == finding.finding_key and f.source_agent_id
    }
    return len(agents) > 1


def _finding_tokens(finding: ReviewerFinding) -> int:
    return estimate_tokens(finding.title) + estimate_tokens(finding.description) \
        + estimate_tokens(finding.reasoning) + estimate_tokens(finding.recommendation) \
        + estimate_tokens(finding.quote)


def _base_tokens(context: ReviewerContext) -> int:
    return _estimate([], context.conflicts)


def _estimate(findings: list[ReviewerFinding], conflicts: list) -> int:
    total = sum(_finding_tokens(f) for f in findings)
    for group in conflicts:
        total += estimate_tokens(group.conflict_type) + estimate_tokens(group.resolution_reason)
    return total

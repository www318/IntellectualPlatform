"""Conflict Resolver 主流程（B3-04-03）。

管线：装载冲突组 + 冻结 Finding + PROPOSED 建议 -> 匹配信号 ->
确定性策略裁决 -> 追加式持久化。

硬边界：
- **绝不修改 B3-03 的 Reviewer 输出**（change_review_decisions 只读）；
- 证据引用必须存在于冻结快照（evidenceId 同源合成规则）；
- 输入全部来自既有产物，不重新执行检测/审查。
"""
from __future__ import annotations

import logging
from typing import Any

from services.change_review.conflict_resolution import persistence
from services.change_review.conflict_resolution.match_signals import (
    compute_pairwise_signals,
)
from services.change_review.conflict_resolution.models import (
    RESOLVER_VERSION,
    ConflictCase,
    ConflictMemberView,
)
from services.change_review.conflict_resolution.policy import decide

logger = logging.getLogger("ipx.change_review.conflict_resolution")


class ConflictResolutionError(ValueError):
    """冲突裁决输入非法（跨租户/跨会话/引用不存在）。"""


def resolve_session_conflicts(
    db,
    tenant_id: str,
    session_id: str,
    decision_run_id: str,
    *,
    resolver_version: str = RESOLVER_VERSION,
) -> dict[str, Any]:
    """对一个 Decision Run 的全部冲突组执行裁决。

    返回 ``{"resolutions": [...], "needsHuman": int, "reused": int}``。
    同输入幂等：重跑复用既有裁决，不产生重复行。
    """
    cases = load_conflict_cases(db, tenant_id, session_id, decision_run_id)
    resolutions = []
    needs_human = 0
    reused = 0
    for case in cases:
        outcome = decide(case)
        stored = persistence.persist_resolution(
            db, case, outcome, tenant_id=tenant_id, resolver_version=resolver_version
        )
        if stored.get("reused"):
            reused += 1
        if stored.get("status") == "NEEDS_HUMAN":
            needs_human += 1
        resolutions.append(stored)
    return {"resolutions": resolutions, "needsHuman": needs_human, "reused": reused}


def load_conflict_cases(
    db,
    tenant_id: str,
    session_id: str,
    decision_run_id: str,
) -> list[ConflictCase]:
    """装载冲突上下文：Conflict Group + Finding + PROPOSED 建议 + 信号。"""
    groups = _load_groups(db, tenant_id, session_id)
    findings = _load_findings(db, tenant_id, session_id)
    proposals = _load_proposals(db, tenant_id, decision_run_id)

    cases: list[ConflictCase] = []
    for group in groups:
        members: list[ConflictMemberView] = []
        for member_row in group["members"]:
            finding_id = member_row["findingId"]
            finding = findings.get(finding_id)
            if finding is None:
                # 成员 Finding 不在本会话：跨会话引用，拒绝装载（安全边界）。
                raise ConflictResolutionError(
                    f"冲突成员 Finding 不属于当前会话：{finding_id}"
                )
            proposal = proposals.get(finding_id)
            members.append(
                ConflictMemberView(
                    finding_id=finding_id,
                    role=member_row.get("role") or "member",
                    category=finding["category"],
                    severity=finding["severity"],
                    title=finding["title"],
                    file_path=finding["file_path"],
                    start_line=finding["start_line"],
                    end_line=finding["end_line"],
                    quote=finding["quote"],
                    verification_status=finding["verification_status"],
                    source_agent_id=finding["source_agent_id"],
                    proposed_verdict=(proposal or {}).get("verdict") or "",
                    proposed_confidence=(proposal or {}).get("confidence"),
                    proposed_decision_id=(proposal or {}).get("id") or "",
                    proposed_rationale=(proposal or {}).get("rationale") or "",
                )
            )
        case = ConflictCase(
            conflict_group_id=group["id"],
            session_id=session_id,
            decision_run_id=decision_run_id,
            conflict_type=group["conflictType"],
            canonical_finding_id=group.get("canonicalFindingId"),
            members=members,
        )
        compute_pairwise_signals(case)
        cases.append(case)
    return cases


def _load_groups(db, tenant_id: str, session_id: str) -> list[dict[str, Any]]:
    from services.change_review.conflict.persistence import load_groups

    return load_groups(db, tenant_id, session_id)


def _load_findings(db, tenant_id: str, session_id: str) -> dict[str, dict[str, Any]]:
    rows = db.execute(
        "SELECT id, category, severity, title, file_path, start_line, end_line,"
        "quote, verification_status, source_agent_id "
        "FROM change_review_findings WHERE tenant_id=? AND session_id=?",
        (tenant_id, session_id),
    ).fetchall()
    findings: dict[str, dict[str, Any]] = {}
    for row in rows:
        findings[str(row["id"])] = {
            "category": row["category"] or "",
            "severity": row["severity"] or "",
            "title": row["title"] or "",
            "file_path": (row["file_path"] or "").lstrip("./"),
            "start_line": int(row["start_line"]) if row["start_line"] is not None else None,
            "end_line": int(row["end_line"]) if row["end_line"] is not None else None,
            "quote": row["quote"] or "",
            "verification_status": row["verification_status"] or "",
            "source_agent_id": str(row["source_agent_id"]) if row["source_agent_id"] else None,
        }
    return findings


def _load_proposals(db, tenant_id: str, decision_run_id: str) -> dict[str, dict[str, Any]]:
    """B3-03 PROPOSED 建议（只读）。"""
    from services.change_review.reviewer.persistence import get_proposed_decisions

    proposals: dict[str, dict[str, Any]] = {}
    for item in get_proposed_decisions(db, tenant_id, decision_run_id):
        proposals[item["findingId"]] = item
    return proposals

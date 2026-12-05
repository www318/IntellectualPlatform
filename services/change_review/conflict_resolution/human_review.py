"""人工介入（B3-04-06）：NEEDS_HUMAN 裁决的人工复核闭环。

通道复用 B3-01 的 ``append_human_decision``（追加式，写
``change_review_human_decisions``，绝不改写 Decision 行）——
满足「Reviewer 输出不被修改」约束：人工裁决是第四份独立产物。

闭环：复核队列 -> 复核包（证据/建议/信号一次给全）-> 人工动作
（OVERRIDE/CONFIRM/REJECT/ESCALATE/NOTE）-> get_decision_history 回放。
"""
from __future__ import annotations

from typing import Any

from services.change_review.conflict_resolution import persistence
from services.change_review.reviewer.decision_persistence import (
    append_human_decision,
    get_decision_history,
)

#: 允许的人工动作（与 B3-01 HUMAN_ACTIONS 一致）。
HUMAN_ACTIONS = ("OVERRIDE", "CONFIRM", "REJECT", "ESCALATE", "NOTE")


class HumanReviewError(ValueError):
    """人工复核输入非法（裁决不存在/非 NEEDS_HUMAN/动作非法）。"""


def human_review_queue(
    db,
    tenant_id: str,
    session_id: str,
) -> list[dict[str, Any]]:
    """列出待人工复核的冲突裁决（status=NEEDS_HUMAN）。"""
    rows = db.execute(
        "SELECT id, decision_run_id, conflict_group_id, conflict_type, rationale "
        "FROM change_review_conflict_resolutions "
        "WHERE tenant_id=? AND session_id=? AND status='NEEDS_HUMAN' "
        "ORDER BY created_at",
        (tenant_id, session_id),
    ).fetchall()
    return [
        {
            "resolutionId": str(row["id"]),
            "decisionRunId": str(row["decision_run_id"]),
            "conflictGroupId": str(row["conflict_group_id"]),
            "conflictType": row["conflict_type"],
            "rationale": row["rationale"] or "",
        }
        for row in rows
    ]


def _resolution_row(
    db,
    tenant_id: str,
    resolution_id: str,
    session_id: str | None = None,
):
    if session_id:
        row = db.execute(
            "SELECT * FROM change_review_conflict_resolutions "
            "WHERE tenant_id=? AND session_id=? AND id=?",
            (tenant_id, session_id, resolution_id),
        ).fetchone()
        if row is None:
            raise HumanReviewError(f"冲突裁决不存在或不属于该会话：{resolution_id}")
        return row
    row = db.execute(
        "SELECT * FROM change_review_conflict_resolutions "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, resolution_id),
    ).fetchone()
    if row is None:
        raise HumanReviewError(f"冲突裁决不存在：{resolution_id}")
    return row


def human_review_packet(
    db,
    tenant_id: str,
    resolution_id: str,
    *,
    session_id: str | None = None,
) -> dict[str, Any]:
    """复核包：裁决 + 成员建议 + 冻结证据 + 决策历史一次给全。"""
    row = _resolution_row(db, tenant_id, resolution_id, session_id)
    stored = persistence._resolution_from_row(row)
    stored["members"] = persistence.load_resolution_members(db, tenant_id, resolution_id)
    history = []
    for member in stored["members"]:
        decision_id = member.get("decisionId") or ""
        if not decision_id:
            # 成员建议可能尚未落为 Decision；带上 PROPOSED decision id 供人工通道。
            decision_id = _proposed_decision_id(db, tenant_id, member["findingId"])
        member["decisionId"] = decision_id
        if decision_id:
            detail = get_decision_history(db, tenant_id, decision_id)
            if detail:
                history.append(detail)
    stored["decisionHistories"] = history
    return stored


def _proposed_decision_id(db, tenant_id: str, finding_id: str) -> str:
    row = db.execute(
        "SELECT id FROM change_review_decisions "
        "WHERE tenant_id=? AND finding_id=? AND stage='PROPOSED' "
        "ORDER BY sequence DESC LIMIT 1",
        (tenant_id, finding_id),
    ).fetchone()
    return str(row["id"]) if row else ""


def apply_human_review(
    db,
    tenant_id: str,
    resolution_id: str,
    *,
    decision_id: str,
    actor_user_id: str,
    action: str,
    new_decision: str = "",
    reason: str = "",
    session_id: str | None = None,
) -> dict[str, Any]:
    """对 NEEDS_HUMAN 裁决关联的 PROPOSED decision 追加人工裁决。

    人工产物写 ``change_review_human_decisions``（追加式，携带 resolution_id）；
    决不修改 Reviewer 的 PROPOSED 行本身。
    """
    if action not in HUMAN_ACTIONS:
        raise HumanReviewError(f"非法人工动作：{action}")
    if not actor_user_id:
        raise HumanReviewError("actor_user_id 不能为空")
    row = _resolution_row(db, tenant_id, resolution_id, session_id)
    if row["status"] != "NEEDS_HUMAN":
        raise HumanReviewError(f"裁决不是 NEEDS_HUMAN 状态：{row['status']}")

    decision = db.execute(
        "SELECT id,session_id,finding_id,decision_run_id FROM change_review_decisions "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, decision_id),
    ).fetchone()
    if decision is None or str(decision["session_id"]) != str(row["session_id"]):
        raise HumanReviewError("Decision 不存在或不属于该裁决所在会话")
    member_ids = {
        str(item["finding_id"])
        for item in db.execute(
            "SELECT finding_id FROM change_review_conflict_resolution_members "
            "WHERE tenant_id=? AND resolution_id=?",
            (tenant_id, resolution_id),
        ).fetchall()
    }
    if member_ids and str(decision["finding_id"]) not in member_ids:
        raise HumanReviewError("Decision 不属于该冲突裁决的成员 Finding")

    human = append_human_decision(
        db,
        tenant_id=tenant_id,
        decision_id=decision_id,
        actor_user_id=actor_user_id,
        action=action,
        new_decision=new_decision,
        reason=reason,
        resolution_id=resolution_id,
    )
    return {
        "humanDecisionId": human.id,
        "decisionId": human.decision_id,
        "resolutionId": resolution_id,
        "decisionRunId": str(decision["decision_run_id"]),
        "action": human.action,
        "previousDecision": human.previous_decision,
        "newDecision": human.new_decision,
        "reason": human.reason,
        "createdAt": human.created_at,
    }

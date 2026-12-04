"""审核任务状态迁移校验。

刻意把 DecisionStage 完全排除在外：人工审核的终态是 APPROVED/REJECTED/
NEEDS_CHANGES，是否 VALIDATED 由 Validator 决定。
"""
from __future__ import annotations

from services.change_review.human_review.exceptions import InvalidTransition
from services.change_review.human_review.models import (
    SUBMITTABLE_STATUSES,
    AssignmentStatus,
    HumanVerdict,
    VERDICT_TO_STATUS,
)

#: 允许撤销的来源状态。
WITHDRAWABLE = (
    AssignmentStatus.PENDING,
    AssignmentStatus.IN_REVIEW,
    AssignmentStatus.NEEDS_CHANGES,
)


def target_status(verdict: HumanVerdict) -> AssignmentStatus:
    return VERDICT_TO_STATUS[verdict]


def assert_can_submit(current: str, verdict: HumanVerdict) -> AssignmentStatus:
    try:
        status = AssignmentStatus(current)
    except ValueError:
        raise InvalidTransition(f"未知审核状态：{current}") from None
    if status not in SUBMITTABLE_STATUSES:
        raise InvalidTransition(f"状态 {current} 不允许再提交裁决")
    if status == AssignmentStatus.NEEDS_CHANGES and verdict == HumanVerdict.REQUEST_REVISION:
        raise InvalidTransition("已经是 NEEDS_CHANGES，不能重复请求修订")
    return target_status(verdict)


def assert_can_withdraw(current: str) -> None:
    try:
        status = AssignmentStatus(current)
    except ValueError:
        raise InvalidTransition(f"未知审核状态：{current}") from None
    if status not in WITHDRAWABLE:
        raise InvalidTransition(f"状态 {current} 不允许撤销")

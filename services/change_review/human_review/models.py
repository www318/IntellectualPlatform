"""Human Review 领域模型：状态机与裁决词表。"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class AssignmentStatus(str, Enum):
    """审核任务状态，与 DecisionStage（PROPOSED/VALIDATED）是两套独立状态机。"""

    PENDING = "PENDING"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    NEEDS_CHANGES = "NEEDS_CHANGES"
    WITHDRAWN = "WITHDRAWN"


class HumanVerdict(str, Enum):
    """人工裁决结论。只是审核意见，不等于 Validator 通过。"""

    ACCEPT = "ACCEPT"
    REJECT = "REJECT"
    REQUEST_REVISION = "REQUEST_REVISION"


#: 裁决 -> 审核任务状态。注意 ACCEPT 不会把 DecisionStage 改成 VALIDATED。
VERDICT_TO_STATUS: dict[HumanVerdict, AssignmentStatus] = {
    HumanVerdict.ACCEPT: AssignmentStatus.APPROVED,
    HumanVerdict.REJECT: AssignmentStatus.REJECTED,
    HumanVerdict.REQUEST_REVISION: AssignmentStatus.NEEDS_CHANGES,
}

#: 未终结状态：同一 Decision 只允许一个。
OPEN_STATUSES = (AssignmentStatus.PENDING, AssignmentStatus.IN_REVIEW)

#: 允许提交裁决的源状态。
SUBMITTABLE_STATUSES = (
    AssignmentStatus.PENDING,
    AssignmentStatus.IN_REVIEW,
    AssignmentStatus.NEEDS_CHANGES,
)


@dataclass
class Assignment:
    id: str
    tenant_id: str
    session_id: str
    decision_id: str
    status: str
    assigned_user_id: str | None
    version: int
    created_by: str
    created_at: str
    updated_at: str


@dataclass
class HumanDecisionRecord:
    id: str
    tenant_id: str
    decision_id: str
    assignment_id: str | None
    actor_user_id: str
    verdict: str
    reason: str
    sequence: int
    created_at: str

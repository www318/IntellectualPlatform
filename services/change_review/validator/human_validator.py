"""Human Decision Validator（B3-05-05）：人工裁决的权限与历史核验。

人工裁决不是无条件可信。核验：
1. 操作者身份与租户归属；
2. 权限等级（查看 < 复核意见 < 最终裁决）；
3. 前后状态链完整（previous_decision 必须与上一状态衔接）；
4. 裁决理由（OVERRIDE/REJECT/ESCALATE 必须给出）；
5. 追加历史语义（人工动作是新行，绝不改写旧行）。

四种人工情况 -> 验证流程走向：
    人工确认   -> 继续验证
    人工驳回   -> 保存驳回历史（终态 REJECTED）
    人工修改   -> 新建决策历史（继续验证）
    证据不足   -> 继续挂起（NEEDS_HUMAN）

权限模型：普通成员查看 / 有复核权限提交意见 / 有裁决权限才可完成最终
人工裁决；不接受通过直接修改数据库跳过权限检查（运行时强制校验）。
"""
from __future__ import annotations

from typing import Any

from services.change_review.reviewer.models import HUMAN_ACTIONS
from services.change_review.validator.enums import (
    CheckCode,
    CheckStatus,
    ExecutionStatus,
    FailureCode,
    FinalResult,
)
from services.change_review.validator.models import ValidationCheck

#: 权限等级：viewer < reviewer < adjudicator。
ROLE_LEVELS = {"viewer": 0, "reviewer": 1, "adjudicator": 2}

#: 动作 -> 所需最低权限等级。
_ACTION_LEVELS = {
    "NOTE": 0,          # 查看即可留言
    "ESCALATE": 1,      # 复核权限可升级
    "CONFIRM": 2,       # 最终裁决
    "REJECT": 2,
    "OVERRIDE": 2,
    # B3-08 Human Review 正式裁决：与 CONFIRM/REJECT 同级。
    "ACCEPT": 2,
    "REQUEST_REVISION": 1,
}

#: 必须给出理由的动作。
_REASON_REQUIRED = {"OVERRIDE", "REJECT", "ESCALATE", "ACCEPT", "REQUEST_REVISION"}


class HumanAuthority:
    """操作者权限声明（由身份层注入，验证器只做核验）。"""

    def __init__(self, *, user_id: str, tenant_id: str, role: str = "viewer") -> None:
        self.user_id = user_id
        self.tenant_id = tenant_id
        self.role = role

    @property
    def level(self) -> int:
        return ROLE_LEVELS.get(self.role, -1)


def validate_human_decision(
    action: str,
    *,
    authority: HumanAuthority | None,
    expected_tenant_id: str,
    reason: str = "",
    previous_decision: str = "",
    current_state: str = "",
) -> list[ValidationCheck]:
    """核验一条人工裁决的合法性。"""
    checks: list[ValidationCheck] = []

    # 1. 动作词表。
    if action not in HUMAN_ACTIONS:
        checks.append(
            ValidationCheck(
                check_code=CheckCode.HUMAN_AUTHORITY,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.HUMAN_AUTHORITY_MISSING,
                details=f"非法人工动作：{action}",
            )
        )
        return checks

    # 2. 身份与租户。
    if authority is None:
        checks.append(
            ValidationCheck(
                check_code=CheckCode.HUMAN_AUTHORITY,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.HUMAN_AUTHORITY_MISSING,
                details="未提供操作者身份，拒绝人工裁决",
            )
        )
        return checks
    if authority.tenant_id != expected_tenant_id:
        checks.append(
            ValidationCheck(
                check_code=CheckCode.HUMAN_AUTHORITY,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.CROSS_TENANT_REFERENCE,
                details="操作者不属于当前租户",
            )
        )
        return checks

    # 3. 权限等级。
    required = _ACTION_LEVELS.get(action, 2)
    if authority.level < required:
        checks.append(
            ValidationCheck(
                check_code=CheckCode.HUMAN_AUTHORITY,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.HUMAN_AUTHORITY_MISSING,
                details=f"权限不足：{action} 需要等级 {required}，操作者为 {authority.role}",
            )
        )
        return checks

    # 4. 前后状态衔接（追加历史：previous_decision 必须等于当前状态）。
    if previous_decision and current_state and previous_decision != current_state:
        checks.append(
            ValidationCheck(
                check_code=CheckCode.HUMAN_AUTHORITY,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.VERDICT_RULE_VIOLATION,
                details=f"前后状态不衔接：{previous_decision} -> {current_state}",
            )
        )
        return checks

    # 5. 理由。
    if action in _REASON_REQUIRED and not reason.strip():
        checks.append(
            ValidationCheck(
                check_code=CheckCode.HUMAN_AUTHORITY,
                status=CheckStatus.FAIL,
                failure_code=FailureCode.HUMAN_AUTHORITY_MISSING,
                details=f"{action} 必须给出裁决理由",
            )
        )
        return checks

    checks.append(
        ValidationCheck(
            check_code=CheckCode.HUMAN_AUTHORITY,
            status=CheckStatus.PASS,
            details=f"操作者 {authority.user_id}（{authority.role}）动作 {action} 合法",
        )
    )
    return checks


def route_human_action(action: str, *, new_decision: str = "") -> str:
    """四种人工情况 -> 验证流程走向。

    返回：
    - ``"continue"``   人工确认 / 人工修改结论 -> 继续验证；
    - ``"rejected"``   人工驳回 -> 保存驳回历史，终态 REJECTED；
    - ``"suspended"``  人工证据不足 -> 继续挂起 NEEDS_HUMAN。
    """
    if action == "REJECT":
        return "rejected"
    if action in ("CONFIRM", "OVERRIDE", "ACCEPT") and (
        action in ("CONFIRM", "ACCEPT") or new_decision
    ):
        return "continue"
    if action == "OVERRIDE" and not new_decision:
        return "suspended"  # 修改结论但没给新结论 = 证据不足
    if action in ("NOTE", "ESCALATE", "REQUEST_REVISION"):
        return "suspended"
    return "suspended"


def terminal_status_for(route: str) -> str:
    return {
        "rejected": ExecutionStatus.REJECTED,
        "suspended": ExecutionStatus.NEEDS_HUMAN,
    }.get(route, ExecutionStatus.SUCCEEDED)


def terminal_result_for(route: str) -> str | None:
    return {
        "rejected": FinalResult.REJECTED,
        "suspended": FinalResult.NEEDS_HUMAN,
    }.get(route)

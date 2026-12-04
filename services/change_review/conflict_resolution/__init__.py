"""Conflict Resolver（B3-04）：冲突裁决引擎。

三层产物严格分离、互不覆盖：
- PROPOSED（B3-03 Reviewer 模型建议）—— 只读输入；
- 冲突裁决（本包，`change_review_conflict_resolutions`）—— 第三份独立产物；
- VALIDATED（B3-05 确定性验证）—— 本轮不做。

裁决全部确定性（策略 + 匹配信号），不引入 LLM；语义无法确定时
诚实输出 NEEDS_HUMAN，不猜测。
"""
from services.change_review.conflict_resolution.models import (
    RESOLVER_VERSION,
    ConflictCase,
    ConflictMemberView,
    MatchSignals,
    ResolutionOutcome,
    ResolutionStatus,
    ResolvedMember,
)

__all__ = [
    "RESOLVER_VERSION",
    "ConflictCase",
    "ConflictMemberView",
    "MatchSignals",
    "ResolutionOutcome",
    "ResolutionStatus",
    "ResolvedMember",
]

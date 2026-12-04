"""Decision Validator（B3-05）：把建议/冲突裁决/人工决定转化为
经证据与一致性验证的 VALIDATED 决策。

硬边界：
- Validator **独立于 Reviewer**——Reviewer 提结论，Validator 验结论，
  同一模型不能既生成又宣布正确；
- VALIDATED ≠ 代码安全，仅表示审查结论通过证据与一致性验证；
- 全程确定性、无 LLM；FAILED（验证器故障）≠ REJECTED（结论错误）；
- 决策历史全部追加式，PROPOSED 行零触碰。
"""
from services.change_review.validator.enums import (
    ALL_CHECK_CODES,
    ALL_FAILURE_CODES,
    CheckCode,
    CheckStatus,
    ExecutionStatus,
    FailureCode,
    FinalResult,
    RESULT_BY_STATUS,
    TERMINAL_STATES,
    can_transition,
)
from services.change_review.validator.models import (
    VALIDATOR_VERSION,
    ValidationCheck,
    ValidationInput,
    ValidationResult,
    excerpt_hash,
)

__all__ = [
    "ALL_CHECK_CODES",
    "ALL_FAILURE_CODES",
    "CheckCode",
    "CheckStatus",
    "ExecutionStatus",
    "FailureCode",
    "FinalResult",
    "RESULT_BY_STATUS",
    "TERMINAL_STATES",
    "VALIDATOR_VERSION",
    "ValidationCheck",
    "ValidationInput",
    "ValidationResult",
    "can_transition",
    "excerpt_hash",
]

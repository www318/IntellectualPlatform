"""验证器状态机与词表（B3-05-01）。

执行状态（status）与最终结论（result）严格分开：
- ``FAILED`` 是验证器故障（DB 超时等），**不等于** ``REJECTED``（结论错误）；
- 只有 ``SUCCEEDED`` 允许产生 VALIDATED 决策；
- 词表与 V113 迁移 CHECK 约束一一对应，不扩展。
"""
from __future__ import annotations


class ExecutionStatus:
    """一次验证运行的执行状态。"""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    REJECTED = "REJECTED"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    FAILED = "FAILED"


#: 合法状态转换：终态无出边；FAILED 可重试但必须新建运行（保留原记录）。
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    ExecutionStatus.QUEUED: frozenset({ExecutionStatus.RUNNING}),
    ExecutionStatus.RUNNING: frozenset({
        ExecutionStatus.SUCCEEDED,
        ExecutionStatus.REJECTED,
        ExecutionStatus.NEEDS_HUMAN,
        ExecutionStatus.FAILED,
    }),
    ExecutionStatus.SUCCEEDED: frozenset(),
    ExecutionStatus.REJECTED: frozenset(),
    ExecutionStatus.NEEDS_HUMAN: frozenset(),
    ExecutionStatus.FAILED: frozenset(),
}

TERMINAL_STATES = frozenset({
    ExecutionStatus.SUCCEEDED,
    ExecutionStatus.REJECTED,
    ExecutionStatus.NEEDS_HUMAN,
    ExecutionStatus.FAILED,
})


def can_transition(from_status: str, to_status: str) -> bool:
    return to_status in ALLOWED_TRANSITIONS.get(from_status, frozenset())


class FinalResult:
    """验证终态产物（写入 VALIDATED 决策的依据）。"""

    VALIDATED = "VALIDATED"
    REJECTED = "REJECTED"
    NEEDS_HUMAN = "NEEDS_HUMAN"


#: 执行状态 -> 终态产物映射；FAILED 无产物（可重试，不代表结论错误）。
RESULT_BY_STATUS: dict[str, str | None] = {
    ExecutionStatus.SUCCEEDED: FinalResult.VALIDATED,
    ExecutionStatus.REJECTED: FinalResult.REJECTED,
    ExecutionStatus.NEEDS_HUMAN: FinalResult.NEEDS_HUMAN,
    ExecutionStatus.FAILED: None,
    ExecutionStatus.QUEUED: None,
    ExecutionStatus.RUNNING: None,
}


class CheckStatus:
    """单个检查项的结果。"""

    PASS = "PASS"
    FAIL = "FAIL"
    WARN = "WARN"
    SKIPPED = "SKIPPED"


class CheckCode:
    """检查项类型（V113 check_code 词表）。"""

    FINDING_EXISTS = "FINDING_EXISTS"
    FILE_IN_DIGEST = "FILE_IN_DIGEST"
    LINE_RANGE = "LINE_RANGE"
    QUOTE_LOCATED = "QUOTE_LOCATED"
    EXCERPT_HASH_MATCH = "EXCERPT_HASH_MATCH"
    VERDICT_RULE = "VERDICT_RULE"
    CONFIDENCE_RANGE = "CONFIDENCE_RANGE"
    CONFLICT_MEMBERSHIP = "CONFLICT_MEMBERSHIP"
    DUPLICATE_TARGET = "DUPLICATE_TARGET"
    SEVERITY_SUPPORTED = "SEVERITY_SUPPORTED"
    HUMAN_AUTHORITY = "HUMAN_AUTHORITY"


ALL_CHECK_CODES = (
    CheckCode.FINDING_EXISTS,
    CheckCode.FILE_IN_DIGEST,
    CheckCode.LINE_RANGE,
    CheckCode.QUOTE_LOCATED,
    CheckCode.EXCERPT_HASH_MATCH,
    CheckCode.VERDICT_RULE,
    CheckCode.CONFIDENCE_RANGE,
    CheckCode.CONFLICT_MEMBERSHIP,
    CheckCode.DUPLICATE_TARGET,
    CheckCode.SEVERITY_SUPPORTED,
    CheckCode.HUMAN_AUTHORITY,
)


class FailureCode:
    """失败原因词表（V113 failure_code 词表）。"""

    INVALID_LINE_RANGE = "INVALID_LINE_RANGE"
    EVIDENCE_NOT_FOUND = "EVIDENCE_NOT_FOUND"
    FILE_NOT_IN_DIGEST = "FILE_NOT_IN_DIGEST"
    EXCERPT_STALE = "EXCERPT_STALE"
    FINDING_MISSING = "FINDING_MISSING"
    CROSS_TENANT_REFERENCE = "CROSS_TENANT_REFERENCE"
    VERDICT_RULE_VIOLATION = "VERDICT_RULE_VIOLATION"
    CONFIDENCE_OUT_OF_RANGE = "CONFIDENCE_OUT_OF_RANGE"
    CONFLICT_MEMBERSHIP_MISMATCH = "CONFLICT_MEMBERSHIP_MISMATCH"
    DUPLICATE_TARGET_INVALID = "DUPLICATE_TARGET_INVALID"
    SEVERITY_UNSUPPORTED = "SEVERITY_UNSUPPORTED"
    HUMAN_AUTHORITY_MISSING = "HUMAN_AUTHORITY_MISSING"


ALL_FAILURE_CODES = (
    FailureCode.INVALID_LINE_RANGE,
    FailureCode.EVIDENCE_NOT_FOUND,
    FailureCode.FILE_NOT_IN_DIGEST,
    FailureCode.EXCERPT_STALE,
    FailureCode.FINDING_MISSING,
    FailureCode.CROSS_TENANT_REFERENCE,
    FailureCode.VERDICT_RULE_VIOLATION,
    FailureCode.CONFIDENCE_OUT_OF_RANGE,
    FailureCode.CONFLICT_MEMBERSHIP_MISMATCH,
    FailureCode.DUPLICATE_TARGET_INVALID,
    FailureCode.SEVERITY_UNSUPPORTED,
    FailureCode.HUMAN_AUTHORITY_MISSING,
)

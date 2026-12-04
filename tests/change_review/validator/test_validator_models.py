"""B3-05-01：Validator 领域模型测试（纯内存）。

覆盖：frozen 输入、状态机（FAILED≠REJECTED）、终态产物映射、
幂等键稳定性/敏感性、证据指纹、检查结果聚合、词表契约。
"""
from __future__ import annotations

import dataclasses

import pytest

from services.change_review.validator import (
    ALL_CHECK_CODES,
    ALL_FAILURE_CODES,
    CheckCode,
    CheckStatus,
    ExecutionStatus,
    FailureCode,
    FinalResult,
    RESULT_BY_STATUS,
    TERMINAL_STATES,
    VALIDATOR_VERSION,
    ValidationCheck,
    ValidationInput,
    ValidationResult,
    can_transition,
    excerpt_hash,
)
from services.change_review.validator.exceptions import (
    AuthorityError,
    IdempotencyConflict,
    ValidatorError,
    ValidatorInputError,
    ValidationStateError,
)


def _input(**overrides) -> ValidationInput:
    base = dict(
        tenant_id="t1",
        session_id="s1",
        decision_run_id="r1",
        finding_id="f1",
        decision_id="d1",
        reviewer_execution_id="e1",
        conflict_resolution_id="cr1",
        human_decision_id="h1",
        context_fingerprint="a" * 64,
    )
    base.update(overrides)
    return ValidationInput(**base)


# --- ValidationInput（frozen） ------------------------------------------------


def test_validation_input_is_frozen():
    rid = _input()
    with pytest.raises(dataclasses.FrozenInstanceError):
        rid.decision_id = "other"  # type: ignore[misc]


def test_validation_input_identity_fields_complete():
    rid = _input()
    payload = rid.as_dict()
    assert payload["tenantId"] == "t1"
    assert payload["humanDecisionId"] == "h1"
    assert payload["contextFingerprint"] == "a" * 64


# --- 幂等键 ------------------------------------------------------------------


def test_request_hash_stable_for_same_input():
    assert _input().request_hash() == _input().request_hash()
    assert _input().input_fingerprint() == _input().input_fingerprint()


def test_request_hash_sensitive_to_every_identity_field():
    base = _input().request_hash()
    for field_name, value in (
        ("tenant_id", "t2"),
        ("session_id", "s2"),
        ("decision_id", "d2"),
        ("decision_run_id", "r2"),
        ("reviewer_execution_id", "e2"),
        ("conflict_resolution_id", "cr2"),
        ("human_decision_id", "h2"),
        ("context_fingerprint", "b" * 64),
    ):
        assert _input(**{field_name: value}).request_hash() != base, field_name


def test_request_hash_sensitive_to_validator_version():
    base = _input().request_hash()
    assert _input().request_hash(validator_version="decision-validator-v2") != base


def test_input_fingerprint_changes_when_human_decision_changes():
    """人工追加新动作 -> human_decision_id 变化 -> 新指纹 -> 新验证运行。"""
    before = _input(human_decision_id="h1").input_fingerprint()
    after = _input(human_decision_id="h2").input_fingerprint()
    assert before != after


# --- 状态机（B3-05-07 §9.2） -------------------------------------------------


def test_state_machine_allows_happy_path():
    assert can_transition(ExecutionStatus.QUEUED, ExecutionStatus.RUNNING)
    assert can_transition(ExecutionStatus.RUNNING, ExecutionStatus.SUCCEEDED)
    assert can_transition(ExecutionStatus.RUNNING, ExecutionStatus.REJECTED)
    assert can_transition(ExecutionStatus.RUNNING, ExecutionStatus.NEEDS_HUMAN)
    assert can_transition(ExecutionStatus.RUNNING, ExecutionStatus.FAILED)


def test_state_machine_rejects_illegal_transitions():
    # 终态无出边：成功后不允许改写、失败后不允许原地复活。
    for terminal in TERMINAL_STATES:
        assert not can_transition(terminal, ExecutionStatus.RUNNING)
        assert not can_transition(terminal, ExecutionStatus.SUCCEEDED)
    # QUEUED 不能跳过 RUNNING 直接成功。
    assert not can_transition(ExecutionStatus.QUEUED, ExecutionStatus.SUCCEEDED)
    # FAILED 不是 REJECTED 的别名。
    assert not can_transition(ExecutionStatus.FAILED, ExecutionStatus.REJECTED)


def test_failed_is_not_rejected():
    """FAILED = 验证器故障（无产物）；REJECTED = 结论错误。语义必须分离。"""
    assert RESULT_BY_STATUS[ExecutionStatus.FAILED] is None
    assert RESULT_BY_STATUS[ExecutionStatus.REJECTED] == FinalResult.REJECTED
    assert ExecutionStatus.FAILED not in (
        FinalResult.VALIDATED, FinalResult.REJECTED, FinalResult.NEEDS_HUMAN
    )
    # 失败可重试但须新建运行：FAILED 是终态（无出边），重试 = 新 run。
    assert ExecutionStatus.FAILED in TERMINAL_STATES


def test_only_succeeded_produces_validated():
    assert RESULT_BY_STATUS[ExecutionStatus.SUCCEEDED] == FinalResult.VALIDATED
    for status in (ExecutionStatus.QUEUED, ExecutionStatus.RUNNING, ExecutionStatus.FAILED):
        assert RESULT_BY_STATUS[status] is None
    result = ValidationResult(validation_id="v1", decision_id="d1", finding_id="f1",
                              status=ExecutionStatus.SUCCEEDED)
    assert result.allows_validated and result.result == FinalResult.VALIDATED
    failed = ValidationResult(validation_id="v2", decision_id="d1", finding_id="f1",
                              status=ExecutionStatus.FAILED)
    assert not failed.allows_validated and failed.result is None


# --- ValidationResult --------------------------------------------------------


def test_validation_result_aggregates_checks():
    checks = (
        ValidationCheck(check_code=CheckCode.QUOTE_LOCATED, status=CheckStatus.FAIL,
                        failure_code=FailureCode.EVIDENCE_NOT_FOUND),
        ValidationCheck(check_code=CheckCode.LINE_RANGE, status=CheckStatus.PASS),
        ValidationCheck(check_code=CheckCode.CONFLICT_MEMBERSHIP, status=CheckStatus.WARN),
    )
    result = ValidationResult(
        validation_id="v1", decision_id="d1", finding_id="f1",
        status=ExecutionStatus.REJECTED, checks=checks,
        failure_codes=(FailureCode.EVIDENCE_NOT_FOUND,),
    )
    assert [c.check_code for c in result.failed_checks()] == [CheckCode.QUOTE_LOCATED]
    assert result.result == FinalResult.REJECTED
    assert result.as_dict()["failureCodes"] == [FailureCode.EVIDENCE_NOT_FOUND]


def test_validation_result_is_frozen():
    result = ValidationResult(validation_id="v1", decision_id="d1", finding_id="f1")
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.status = ExecutionStatus.SUCCEEDED  # type: ignore[misc]


# --- 证据指纹（§4.4） --------------------------------------------------------


def test_excerpt_hash_stable_and_content_sensitive():
    h1 = excerpt_hash("src/a.py", 1, 3, "bad()")
    assert h1 == excerpt_hash("./src/a.py", 1, 3, "bad()")  # 路径规范化
    assert h1 != excerpt_hash("src/a.py", 1, 4, "bad()")    # 行号变化
    assert h1 != excerpt_hash("src/a.py", 1, 3, "bad(2)")   # 引文变化
    assert h1 != excerpt_hash("src/b.py", 1, 3, "bad()")    # 文件变化
    assert len(h1) == 64


def test_excerpt_hash_handles_missing_lines():
    assert excerpt_hash("src/a.py", None, None, "") != excerpt_hash("src/a.py", 1, 1, "")


# --- 词表契约（V113 同步） ---------------------------------------------------


def test_vocabularies_are_stable():
    assert VALIDATOR_VERSION == "decision-validator-v1"
    assert ExecutionStatus.NEEDS_HUMAN == "NEEDS_HUMAN"
    assert CheckStatus.SKIPPED == "SKIPPED"
    # 检查码/失败码不重复、非空。
    assert len(set(ALL_CHECK_CODES)) == len(ALL_CHECK_CODES) == 11
    assert len(set(ALL_FAILURE_CODES)) == len(ALL_FAILURE_CODES) == 12
    assert CheckCode.HUMAN_AUTHORITY in ALL_CHECK_CODES
    assert FailureCode.CONFLICT_MEMBERSHIP_MISMATCH in ALL_FAILURE_CODES
    # 攻击场景失败码齐备（B3-05-09 预置）。
    assert FailureCode.INVALID_LINE_RANGE == "INVALID_LINE_RANGE"
    assert FailureCode.EVIDENCE_NOT_FOUND == "EVIDENCE_NOT_FOUND"


# --- 异常层级 ----------------------------------------------------------------


def test_exception_hierarchy():
    assert issubclass(ValidatorInputError, ValidatorError)
    assert issubclass(AuthorityError, ValidatorError)
    assert issubclass(IdempotencyConflict, ValidatorError)
    assert issubclass(ValidationStateError, ValidatorError)
    assert not issubclass(ValidatorInputError, AuthorityError)

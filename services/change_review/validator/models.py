"""Validator 领域模型（B3-05-01）。

- ``ValidationInput``（frozen）：只承载**已持久化**、有明确身份的审查
  对象引用；验证期间不可修改。Validator 不接收任意模型输出——
  PROPOSED / 冲突裁决 / 人工裁决都已是库中实体，按 ID 拉取后验证。
- ``ValidationCheck``（frozen）：单项检查结果；检查失败不抛异常。
- ``ValidationResult``（frozen）：一次验证的完整产物；执行状态与
  终态结论分离（FAILED ≠ REJECTED）。

幂等键（B3-05-07 设计）：
    K = SHA256(tenant_id ‖ session_id ‖ decision_id
               ‖ input_fingerprint ‖ validator_version)
input_fingerprint 覆盖 PROPOSED + 冲突裁决 + 人工历史的规范 JSON——
人工追加新动作后指纹变化，产生新验证运行，旧记录保留。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from services.change_review.validator.enums import (
    CheckStatus,
    ExecutionStatus,
    FinalResult,
    RESULT_BY_STATUS,
)

#: 验证器版本；验证规则变化必须递增，幂等键随之变化。
VALIDATOR_VERSION = "decision-validator-v1"


@dataclass(frozen=True)
class ValidationInput:
    """一次验证的输入引用（全部是库中实体的 ID，无自由文本）。"""

    tenant_id: str
    session_id: str
    decision_run_id: str
    finding_id: str
    decision_id: str
    reviewer_execution_id: str | None = None
    conflict_resolution_id: str | None = None
    human_decision_id: str | None = None
    context_fingerprint: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenantId": self.tenant_id,
            "sessionId": self.session_id,
            "decisionRunId": self.decision_run_id,
            "findingId": self.finding_id,
            "decisionId": self.decision_id,
            "reviewerExecutionId": self.reviewer_execution_id or "",
            "conflictResolutionId": self.conflict_resolution_id or "",
            "humanDecisionId": self.human_decision_id or "",
            "contextFingerprint": self.context_fingerprint,
        }

    def input_fingerprint(self) -> str:
        """内容指纹：PROPOSED + 冲突裁决 + 人工历史变化都会改变它。"""
        return hashlib.sha256(
            json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

    def request_hash(self, *, validator_version: str = VALIDATOR_VERSION) -> str:
        payload = json.dumps(
            {
                "tenantId": self.tenant_id,
                "sessionId": self.session_id,
                "decisionId": self.decision_id,
                "inputFingerprint": self.input_fingerprint(),
                "validatorVersion": validator_version,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ValidationCheck:
    """单项检查结果。``details`` 只存脱敏诊断信息。"""

    check_code: str
    status: str = CheckStatus.PASS
    evidence_ref: str = ""
    failure_code: str = ""
    details: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "checkCode": self.check_code,
            "status": self.status,
            "evidenceRef": self.evidence_ref,
            "failureCode": self.failure_code,
            "details": self.details,
        }

    @property
    def passed(self) -> bool:
        return self.status == CheckStatus.PASS


@dataclass(frozen=True)
class ValidationResult:
    """一次验证运行的完整产物（不可变）。"""

    validation_id: str
    decision_id: str
    finding_id: str
    status: str = ExecutionStatus.QUEUED
    checks: tuple[ValidationCheck, ...] = ()
    failure_codes: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    evidence_verified: bool = False
    conflict_verified: bool = False
    authority_verified: bool = False
    validator_version: str = VALIDATOR_VERSION

    @property
    def result(self) -> str | None:
        """终态产物：SUCCEEDED->VALIDATED；FAILED 无产物（≠ REJECTED）。"""
        return RESULT_BY_STATUS.get(self.status)

    @property
    def is_terminal(self) -> bool:
        from services.change_review.validator.enums import TERMINAL_STATES

        return self.status in TERMINAL_STATES

    @property
    def allows_validated(self) -> bool:
        """只有 SUCCEEDED 允许追加 VALIDATED 决策。"""
        return self.status == ExecutionStatus.SUCCEEDED

    def failed_checks(self) -> tuple[ValidationCheck, ...]:
        return tuple(c for c in self.checks if c.status == CheckStatus.FAIL)

    def as_dict(self) -> dict[str, Any]:
        return {
            "validationId": self.validation_id,
            "decisionId": self.decision_id,
            "findingId": self.finding_id,
            "status": self.status,
            "result": self.result,
            "checks": [c.as_dict() for c in self.checks],
            "failureCodes": list(self.failure_codes),
            "warnings": list(self.warnings),
            "evidenceVerified": self.evidence_verified,
            "conflictVerified": self.conflict_verified,
            "authorityVerified": self.authority_verified,
            "validatorVersion": self.validator_version,
        }


def excerpt_hash(file_path: str, start_line: int | None, end_line: int | None, excerpt: str) -> str:
    """证据内容指纹：H_e = SHA256(file ‖ start ‖ end ‖ excerpt)。

    保存指纹，避免后续内容变化时静默复用旧证据（B3-05-02 §4.4）。
    """
    payload = "\u0000".join([
        (file_path or "").strip().lstrip("./"),
        "" if start_line is None else str(start_line),
        "" if end_line is None else str(end_line),
        excerpt or "",
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

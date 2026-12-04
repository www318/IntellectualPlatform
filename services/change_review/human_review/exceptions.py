"""Human Review 领域异常，映射到稳定的 HTTP 语义。"""
from __future__ import annotations


class HumanReviewError(Exception):
    status_code = 400

    def __init__(self, message: str, *, latest: dict | None = None) -> None:
        super().__init__(message)
        self.latest = latest


class AssignmentNotFound(HumanReviewError):
    status_code = 404


class DecisionNotFound(HumanReviewError):
    status_code = 404


class AssignmentExists(HumanReviewError):
    status_code = 409


class VersionConflict(HumanReviewError):
    """乐观锁：客户端持有的版本已过期。"""

    status_code = 409


class IdempotencyConflict(HumanReviewError):
    """同一 Idempotency-Key 被用于不同请求体。"""

    status_code = 409


class InvalidTransition(HumanReviewError):
    status_code = 422


class NotPermitted(HumanReviewError):
    status_code = 403


class InvalidVerdict(HumanReviewError):
    status_code = 400

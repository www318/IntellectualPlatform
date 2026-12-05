"""交付授权领域异常，映射到稳定 HTTP 语义。"""
from __future__ import annotations

from typing import Any


class DeliveryError(Exception):
    status_code = 400

    def __init__(self, message: str, *, latest: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.latest = latest


class SessionNotFound(DeliveryError):
    status_code = 404


class NotPermitted(DeliveryError):
    status_code = 403


class GateNotReady(DeliveryError):
    """门禁仍有未豁免的阻断项，APPROVE 被拒绝。"""

    status_code = 409


class GateFingerprintConflict(DeliveryError):
    """客户端基于旧门禁快照提交授权，必须重新读取。"""

    status_code = 409


class InvalidWaiver(DeliveryError):
    status_code = 422


class InvalidAuthorization(DeliveryError):
    status_code = 400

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


class AuthorizationNotFound(DeliveryError):
    """指定的交付授权不存在或不属于当前会话。"""

    status_code = 404


class AuthorizationSuperseded(DeliveryError):
    """授权已被更新的记录替换、撤销，或本身不是放行动作。"""

    status_code = 409


class ApplyTargetInvalid(DeliveryError):
    """Worktree / 设备 / 工作区当前不可用于 Apply。"""

    status_code = 409


class ApplyPlanConflict(DeliveryError):
    """计划里仍有无法安全写入的文件；latest 附带完整计划。"""

    status_code = 409


class ApplyPlanChanged(DeliveryError):
    """计划在人工确认后发生变化；latest 附带最新计划。"""

    status_code = 409


class ApplyInProgress(DeliveryError):
    """同一会话 + 授权已有进行中的 Apply。"""

    status_code = 409


class ApplyDeviceError(DeliveryError):
    """设备不可达或设备侧拒绝执行。"""

    status_code = 409


class ApplyFailed(DeliveryError):
    """部分或全部文件写入失败；latest 附带最新 Apply 记录。"""

    status_code = 409

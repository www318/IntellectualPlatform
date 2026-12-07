"""Frozen ``ipx-tool-proxy-v1`` contract (types and validation only).

This module defines the wire messages an external Harness will use to ask IPX
to execute a tool *on its behalf*. HARNESS-01 only freezes the schema: no
gateway is wired to it, and the existing JSONL/ACP tool-event handling is
unchanged. Messages are validated against
``contracts/json-schema/ipx-tool-proxy.v1.json`` behaviour.

Identity boundary: ``tenant_id``, ``user_id``, ``agent_id``, ``run_id``,
``project_id``, ``task_id``, ``device_id``, ``worktree_id``, ``files_scope``
and ``allowed_tools`` are server-side run context. A tool request that carries
any of them is rejected — a process-owned copy is never an authorization
source.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

TOOL_PROXY_PROTOCOL = "ipx-tool-proxy-v1"
REQUEST_TYPE = "tool_request"
RESPONSE_TYPE = "tool_response"
EXECUTION_STATUSES = ("succeeded", "failed", "denied", "cancelled", "timed_out")
DEFAULT_TIMEOUT_MS = 60_000
MAX_TIMEOUT_MS = 3_600_000

IDENTITY_FIELDS = (
    "tenant_id",
    "user_id",
    "agent_id",
    "run_id",
    "project_id",
    "task_id",
    "device_id",
    "worktree_id",
    "files_scope",
    "allowed_tools",
)

_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_TOOL_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,200}$")
_ERROR_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")

_REQUEST_FIELDS = frozenset({
    "type", "protocol", "request_id", "tool_name", "arguments", "timeout_ms", "cancelled",
})
_RESPONSE_FIELDS = frozenset({
    "type", "protocol", "request_id", "status", "result", "error", "duration_ms", "cancelled",
})
_ERROR_FIELDS = frozenset({"code", "message", "retryable", "details"})


class ToolProxyContractError(ValueError):
    """A tool-proxy message violates the frozen v1 contract."""


def _object(payload: Any, label: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ToolProxyContractError(f"{label} 必须是对象")
    return payload


def _text(value: Any, label: str, pattern: re.Pattern[str], maximum: int) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum or not pattern.fullmatch(value):
        raise ToolProxyContractError(f"{label} 无效")
    return value


def _boolean(value: Any, label: str, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ToolProxyContractError(f"{label} 必须是布尔值")
    return value


def _duration(value: Any, label: str, *, maximum: int) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
        raise ToolProxyContractError(f"{label} 必须是 0-{maximum} 的整数")
    return value


def _timeout(value: Any) -> int:
    if value is None:
        return DEFAULT_TIMEOUT_MS
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_TIMEOUT_MS:
        raise ToolProxyContractError(f"timeout_ms 必须是 1-{MAX_TIMEOUT_MS} 的整数")
    return value


@dataclass(frozen=True)
class TrustedRunIdentity:
    """Server-owned identity attached to a tool proxy request.

    Never constructed from an external Harness payload. Every field is read
    from the trusted Run context (database / authenticated request), not from
    the subprocess.
    """

    tenant_id: str
    user_id: str
    agent_id: str
    run_id: str
    project_id: str = ""
    task_id: str = ""
    device_id: str = ""
    worktree_id: str = ""
    files_scope: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "user_id": self.user_id,
            "agent_id": self.agent_id,
            "run_id": self.run_id,
            "project_id": self.project_id,
            "task_id": self.task_id,
            "device_id": self.device_id,
            "worktree_id": self.worktree_id,
            "files_scope": list(self.files_scope),
            "allowed_tools": list(self.allowed_tools),
        }


def assert_no_identity_fields(payload: Mapping[str, Any]) -> None:
    """Reject server-owned identity keys smuggled into a harness message."""
    found = sorted(set(payload) & set(IDENTITY_FIELDS))
    if found:
        raise ToolProxyContractError(
            "工具代理消息不得携带身份字段（来自可信服务端上下文）: " + ", ".join(found)
        )


@dataclass(frozen=True)
class ToolError:
    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Any) -> "ToolError":
        data = _object(payload, "error")
        unknown = sorted(set(data) - _ERROR_FIELDS)
        if unknown:
            raise ToolProxyContractError(f"error 包含未知字段: {', '.join(unknown)}")
        code = data.get("code")
        if not isinstance(code, str) or not _ERROR_CODE_PATTERN.fullmatch(code):
            raise ToolProxyContractError("error.code 无效")
        message = data.get("message")
        if not isinstance(message, str) or not message or len(message) > 1000:
            raise ToolProxyContractError("error.message 必须是 1-1000 字符的字符串")
        details = data.get("details") or {}
        if not isinstance(details, dict):
            raise ToolProxyContractError("error.details 必须是对象")
        return cls(code=code, message=message, retryable=_boolean(data.get("retryable"), "error.retryable"), details=details)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "details": self.details,
        }


@dataclass(frozen=True)
class ToolRequest:
    """A Harness asking IPX to execute one tool under IPX's policy."""

    request_id: str
    tool_name: str
    arguments: dict[str, Any]
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    cancelled: bool = False
    protocol: str = TOOL_PROXY_PROTOCOL

    @classmethod
    def from_dict(cls, payload: Any) -> "ToolRequest":
        data = _object(payload, "tool_request")
        assert_no_identity_fields(data)
        unknown = sorted(set(data) - _REQUEST_FIELDS)
        if unknown:
            raise ToolProxyContractError(f"tool_request 包含未知字段: {', '.join(unknown)}")
        if data.get("type") != REQUEST_TYPE:
            raise ToolProxyContractError("type 必须是 tool_request")
        if data.get("protocol") != TOOL_PROXY_PROTOCOL:
            raise ToolProxyContractError(f"protocol 必须是 {TOOL_PROXY_PROTOCOL}")
        arguments = data.get("arguments")
        if not isinstance(arguments, dict):
            raise ToolProxyContractError("arguments 必须是对象")
        return cls(
            request_id=_text(data.get("request_id"), "request_id", _ID_PATTERN, 128),
            tool_name=_text(data.get("tool_name"), "tool_name", _TOOL_PATTERN, 200),
            arguments=arguments,
            timeout_ms=_timeout(data.get("timeout_ms")),
            cancelled=_boolean(data.get("cancelled"), "cancelled"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": REQUEST_TYPE,
            "protocol": self.protocol,
            "request_id": self.request_id,
            "tool_name": self.tool_name,
            "arguments": self.arguments,
            "timeout_ms": self.timeout_ms,
            "cancelled": self.cancelled,
        }


@dataclass(frozen=True)
class ToolResponse:
    """IPX's structured answer to one :class:`ToolRequest`."""

    request_id: str
    status: str
    result: Any = None
    error: ToolError | None = None
    duration_ms: int = 0
    cancelled: bool = False
    protocol: str = TOOL_PROXY_PROTOCOL

    @classmethod
    def from_dict(cls, payload: Any) -> "ToolResponse":
        data = _object(payload, "tool_response")
        assert_no_identity_fields(data)
        unknown = sorted(set(data) - _RESPONSE_FIELDS)
        if unknown:
            raise ToolProxyContractError(f"tool_response 包含未知字段: {', '.join(unknown)}")
        if data.get("type") != RESPONSE_TYPE:
            raise ToolProxyContractError("type 必须是 tool_response")
        if data.get("protocol") != TOOL_PROXY_PROTOCOL:
            raise ToolProxyContractError(f"protocol 必须是 {TOOL_PROXY_PROTOCOL}")
        status = data.get("status")
        if status not in EXECUTION_STATUSES:
            raise ToolProxyContractError(
                f"status 必须是 {', '.join(EXECUTION_STATUSES)} 之一"
            )
        raw_error = data.get("error")
        error = ToolError.from_dict(raw_error) if raw_error is not None else None
        if status in {"failed", "denied", "timed_out"} and error is None:
            raise ToolProxyContractError(f"status={status} 必须提供结构化 error")
        return cls(
            request_id=_text(data.get("request_id"), "request_id", _ID_PATTERN, 128),
            status=status,
            result=data.get("result"),
            error=error,
            duration_ms=_duration(data.get("duration_ms"), "duration_ms", maximum=MAX_TIMEOUT_MS),
            cancelled=_boolean(data.get("cancelled"), "cancelled"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": RESPONSE_TYPE,
            "protocol": self.protocol,
            "request_id": self.request_id,
            "status": self.status,
            "result": self.result,
            "error": self.error.to_dict() if self.error else None,
            "duration_ms": self.duration_ms,
            "cancelled": self.cancelled,
        }

"""IPX Context Engine Phase 7 Batch 1：统一记忆访问上下文。

租户身份只能来自**可信认证上下文**（JWT 解析结果或内部服务签名），绝不
接受请求体里自报的 tenant_id 作为授权依据。所有记忆/图谱/向量查询都应
接收 ``ContextAccess`` 而不是裸 tenant 字符串：

* ``ContextAccess.from_auth(auth)`` —— HTTP 用户路径（``current_user`` 依赖
  的解析结果，租户来自令牌）；
* ``ContextAccess.service(tenant_id, ...)`` —— Worker / 内部服务路径（服务
  身份 + 已验证的租户绑定，不是伪装用户）。

``allowed_projects`` 为 Project ACL 预留：非空时查询应附加项目范围过滤。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


class ContextAccessError(ValueError):
    """访问上下文非法：缺租户、来源不可信或标识格式错误。"""


@dataclass(frozen=True)
class ContextAccess:
    tenant_id: str
    user_id: str | None = None
    roles: tuple[str, ...] = ()
    allowed_projects: tuple[str, ...] = ()
    source: str = "user"

    def __post_init__(self) -> None:
        tenant = str(self.tenant_id or "").strip()
        if not tenant:
            raise ContextAccessError("tenant_id is required")
        if not _UUID.match(tenant):
            raise ContextAccessError("tenant_id must be a UUID")
        if self.source not in {"user", "service", "worker", "internal"}:
            raise ContextAccessError(f"untrusted access source: {self.source}")
        if self.user_id is not None and not str(self.user_id).strip():
            raise ContextAccessError("user_id must be non-empty when provided")

    @classmethod
    def from_auth(cls, auth: dict) -> "ContextAccess":
        """从已验证的令牌上下文构造；租户只认 ``auth['tenant']``。"""
        if not isinstance(auth, dict):
            raise ContextAccessError("auth context must be a mapping")
        roles = auth.get("roles") or ()
        return cls(
            tenant_id=str(auth.get("tenant") or ""),
            user_id=str(auth["sub"]) if auth.get("sub") else None,
            roles=tuple(str(role) for role in roles),
            source="user",
        )

    @classmethod
    def service(cls, tenant_id: str, *, source: str = "worker",
                allowed_projects: tuple[str, ...] = (),
                service_name: str | None = None) -> "ContextAccess":
        """内部服务/Worker 身份：租户来自已验证的事件或签名载荷。

        ``service_name`` 是签名里的服务标识（如 ``context-worker``），保留
        在 ``user_id``（``svc:`` 前缀）供审计与授权区分「哪个服务在操作」。
        """
        return cls(
            tenant_id=str(tenant_id or ""),
            user_id=f"svc:{service_name}" if service_name else None,
            roles=(),
            allowed_projects=allowed_projects,
            source=source,
        )

    @property
    def is_service(self) -> bool:
        return self.source in {"service", "worker", "internal"}


def tenant_of(access: ContextAccess | str) -> str:
    """兼容入口：接受 ``ContextAccess`` 或（过渡期的）租户字符串。"""
    if isinstance(access, ContextAccess):
        return access.tenant_id
    value = str(access or "").strip()
    if not value or not _UUID.match(value):
        raise ContextAccessError("tenant_id must be a UUID")
    return value


def ensure_tenant_rows(
    rows, access: ContextAccess | str, *, key: str = "tenant_id"
) -> list[dict]:
    """防御性租户校验（fail-closed）：结果行混入他租户数据立即失败。

    所有记忆/事实/文档检索路径在取数后统一过这道闸：即使某处 SQL 忘写
    ``tenant_id`` 过滤，跨租户行也到不了调用方（抛 ``ContextAccessError``）。
    行里没有 ``tenant_id`` 列时跳过（纯文本行等无租户列的结果）。
    """
    tenant = tenant_of(access)
    checked: list[dict] = []
    for row in rows or []:
        item = dict(row)
        row_tenant = str(item.get(key) or "")
        if row_tenant and row_tenant != tenant:
            raise ContextAccessError(
                f"cross-tenant row detected: {key}={row_tenant} != {tenant}"
            )
        checked.append(item)
    return checked

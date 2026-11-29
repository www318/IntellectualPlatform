"""IPX Guard 的策略内核（文档 §11.2）。

文档规定：

    Effective Permission = Tenant Scope AND User Permission AND Agent Permission
                         AND Tool Permission AND Resource Permission AND Runtime Policy

这里按六层逐层判定，任一层拒绝即最终拒绝，allow 不能覆盖 deny。带外部副作用
的动作不会直接放行，而是返回 ``human_approval_required`` 义务——审批必须绑定
到具体操作，不能变成永久授权。

身份由服务端注入：``context["agent_id"]`` 自称存在但没有可信 Principal 时直接
拒绝，防止大模型伪造 Agent 身份。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Mapping

#: 需要人工审批的外部副作用动作（§9.3、§11.3）。
SIDE_EFFECT_ACTIONS = frozenset({"write", "create", "update", "delete", "execute", "send", "publish", "approve"})

#: ReBAC 关系继承：owner ⊃ editor ⊃ viewer。
RELATION_GRANTS: dict[str, frozenset[str]] = {
    "owner": frozenset({"*"}),
    "editor": frozenset({"read", "write", "update", "create"}),
    "viewer": frozenset({"read"}),
}
_RELATION_CHAIN = {"owner": ("owner", "editor", "viewer"), "editor": ("editor", "viewer"), "viewer": ("viewer",)}


@dataclass(frozen=True, slots=True)
class Principal:
    """调用链上的一跳：用户、Agent 或工具。"""

    id: str
    kind: str
    tenant_id: str
    permissions: frozenset[str] = frozenset()
    roles: frozenset[str] = frozenset()
    attributes: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in {"user", "agent", "tool", "service"}:
            raise ValueError(f"unsupported principal kind: {self.kind}")
        if not self.id or not self.tenant_id:
            raise ValueError("principal requires id and tenant_id")


@dataclass(frozen=True, slots=True)
class AclEntry:
    """资源上的直接授权；``expires_at`` 让授权可以过期，而不是永久有效。"""

    subject_id: str
    permissions: frozenset[str]
    expires_at: datetime | None = None

    def active(self, now: datetime) -> bool:
        return self.expires_at is None or self.expires_at > now


@dataclass(frozen=True, slots=True)
class Resource:
    id: str
    tenant_id: str
    kind: str
    owner_id: str = ""
    acl: tuple[AclEntry, ...] = ()
    attributes: Mapping[str, Any] = field(default_factory=dict)
    risk_level: int = 0


@dataclass(frozen=True, slots=True)
class AbacRule:
    """声明式 ABAC 规则；所有条件都满足才命中，``effect`` 决定放行还是拒绝。"""

    name: str
    effect: str = "deny"
    action: str | None = None
    subject_attribute: str | None = None
    resource_attribute: str | None = None
    equals: Any = None

    def __post_init__(self) -> None:
        if self.effect not in {"allow", "deny"}:
            raise ValueError("abac effect must be 'allow' or 'deny'")

    def matches(self, principal: Principal, resource: Resource, action: str) -> bool:
        if self.action is not None and self.action != action:
            return False
        if self.subject_attribute is not None and principal.attributes.get(self.subject_attribute) != self.equals:
            return False
        if self.resource_attribute is not None and resource.attributes.get(self.resource_attribute) != self.equals:
            return False
        return True


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    reasons: tuple[str, ...] = ()
    obligations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "reasons": list(self.reasons), "obligations": list(self.obligations)}


class PolicyEngine:
    """六层判定引擎。

    ``role_grants`` 把角色展开成 ``<resource_kind>:<action>`` 权限；ReBAC 关系
    通过 ``add_relation`` 登记；ACL 与 ABAC 直接挂在请求上。
    """

    def __init__(self, *, role_grants: Mapping[str, Iterable[str]] | None = None,
                 abac_rules: Iterable[AbacRule] = (), allowed_channels: Iterable[str] | None = None,
                 approval_actions: Iterable[str] = SIDE_EFFECT_ACTIONS, max_risk_level: int = 3) -> None:
        self._role_grants = {role: set(perms) for role, perms in (role_grants or {}).items()}
        self._abac = tuple(abac_rules)
        self._channels = frozenset(allowed_channels) if allowed_channels is not None else None
        self._approval_actions = frozenset(approval_actions)
        self._max_risk = max_risk_level
        self._relations: set[tuple[str, str, str]] = set()

    def grant(self, role: str, permission: str) -> None:
        self._role_grants.setdefault(role, set()).add(permission)

    def add_relation(self, resource_id: str, relation: str, subject: str) -> None:
        """登记 ReBAC 元组；subject 可以是 ``group:eng#member`` 这样的主体集。"""
        if relation not in RELATION_GRANTS:
            raise ValueError(f"unsupported relation: {relation}")
        self._relations.add((resource_id, relation, subject))

    def relations_of(self, principal: Principal, resource: Resource) -> frozenset[str]:
        groups = {f"group:{group}#member" for group in principal.attributes.get("groups", ())}
        subjects = {principal.id, *groups}
        direct = {relation for rid, relation, subject in self._relations
                  if rid == resource.id and subject in subjects}
        expanded: set[str] = set()
        for relation in direct:
            expanded.update(_RELATION_CHAIN[relation])
        return frozenset(expanded)

    def decide(self, *, user: Principal, resource: Resource, action: str,
               agent: Principal | None = None, tool: Principal | None = None,
               context: Mapping[str, Any] | None = None, now: datetime | None = None) -> Decision:
        ctx = dict(context or {})
        reasons: list[str] = []
        obligations: set[str] = set()

        if user.tenant_id != resource.tenant_id:
            reasons.append("tenant_scope")
        if agent is not None and agent.tenant_id != resource.tenant_id:
            reasons.append("tenant_scope:agent")
        if ctx.get("agent_id") and agent is None:
            reasons.append("agent_identity_unverified")
        if ctx.get("tool_id") and tool is None:
            reasons.append("tool_identity_unverified")

        if not self._permits(user, resource, action, now):
            reasons.append("user_permission")
        if agent is not None and not self._permits(agent, resource, action, now):
            reasons.append("agent_permission")
        if tool is not None and not self._permits(tool, resource, action, now):
            reasons.append("tool_permission")

        denied_by = [rule.name for rule in self._abac
                     if rule.effect == "deny" and rule.matches(user, resource, action)]
        reasons.extend(f"abac_deny:{name}" for name in denied_by)

        channel = ctx.get("channel")
        if self._channels is not None and channel is not None and channel not in self._channels:
            reasons.append("runtime_channel")
        if resource.risk_level > self._max_risk:
            reasons.append("runtime_risk")
        if ctx.get("granted") is False:
            reasons.append("runtime_grant_missing")

        abac_allow = any(rule.effect == "allow" and rule.matches(user, resource, action) for rule in self._abac)
        allowed = not reasons
        if not allowed and abac_allow and reasons == ["user_permission"]:
            # ABAC 只能补救「用户权限」一层，不能绕过租户与运行时策略。
            allowed = True
            reasons = []

        if action in self._approval_actions and not ctx.get("approval_token"):
            obligations.add("human_approval_required")
            obligations.add("execution_grant:temporary")
        return Decision(allowed=allowed, reasons=tuple(reasons), obligations=tuple(sorted(obligations)))

    def _permits(self, principal: Principal, resource: Resource, action: str, now: datetime | None) -> bool:
        permission = f"{resource.kind}:{action}"
        if permission in principal.permissions or "*" in principal.permissions:
            return True
        for role in principal.roles:
            granted = self._role_grants.get(role, ())
            if permission in granted or "*" in granted or f"{resource.kind}:*" in granted:
                return True
        if resource.owner_id and resource.owner_id == principal.id:
            return True
        if {"owner", "editor", "viewer"} & self.relations_of(principal, resource):
            for relation in self.relations_of(principal, resource):
                if self._relation_allows(relation, action):
                    return True
        moment = now or datetime.now().astimezone()
        for entry in resource.acl:
            if entry.subject_id == principal.id and entry.active(moment) and self._entry_allows(entry, resource, action):
                return True
        for group in principal.attributes.get("groups", ()):
            for entry in resource.acl:
                if entry.subject_id == f"group:{group}" and entry.active(moment) and self._entry_allows(entry, resource, action):
                    return True
        return False

    @staticmethod
    def _relation_allows(relation: str, action: str) -> bool:
        grants = RELATION_GRANTS[relation]
        return "*" in grants or action in grants

    @staticmethod
    def _entry_allows(entry: AclEntry, resource: Resource, action: str) -> bool:
        for permission in entry.permissions:
            if permission in {"*", action, f"{resource.kind}:{action}", f"{resource.kind}:*"}:
                return True
        return False

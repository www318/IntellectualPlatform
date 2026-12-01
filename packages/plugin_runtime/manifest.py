"""Plugin L1 声明式清单（permissions + hooks）。

Plugin 是租户级扩展，最容易变成越权后门，所以 L1 刻意做成「声明式」：
插件只能声明它要什么权限、要在哪些事件点做什么，不能携带任意可执行代码。

安全边界（与 skill_sdk 一致的最小权限原则）：

* ``permissions`` 采用 ``<resource>:<action>`` 格式，与 policy_core 对齐；
* 声明了 tool hook 的插件，必须声明对应的 tool 域权限——``observe`` 只读，
  要求 ``tool:read``；``deny`` / ``require_approval`` 干预执行流，要求
  ``tool:execute``；插件不能拦截它没有权限接触的能力；
* ``tool.post_invoke`` 阶段只允许 ``observe``：执行已经发生，事后「拒绝」没有
  意义，只会被拿来假装有治理能力。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

#: 事件点：L1 只挂在工具调用前后。
HOOK_EVENTS = frozenset({"tool.pre_invoke", "tool.post_invoke"})

#: 声明式动作：拒绝 / 附加人工审批 / 只读观测。
HOOK_EFFECTS = frozenset({"deny", "require_approval", "observe"})

#: 每个 effect 需要的最小 tool 域权限。
_EFFECT_PERMISSION: dict[str, frozenset[str]] = {
    "deny": frozenset({"tool:execute", "tool:*"}),
    "require_approval": frozenset({"tool:execute", "tool:*"}),
    "observe": frozenset({"tool:read", "tool:*"}),
}

_KEY = re.compile(r"^[a-z][a-z0-9_.-]{1,127}$")
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
_PERMISSION = re.compile(r"^[a-z][a-z0-9_]*:[a-z][a-z0-9_*]*$")
_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")


def _valid_tool_pattern(tool: str) -> bool:
    """tool 匹配支持精确名、通配 ``*``，以及前缀 ``acme.*``。"""
    if tool == "*":
        return True
    if tool.endswith(".*"):
        return bool(_TOOL_NAME.match(tool[:-2]))
    return bool(_TOOL_NAME.match(tool))


class PluginValidationError(ValueError):
    """插件清单格式或语义非法。"""


class PluginPermissionError(PermissionError):
    """插件试图获得它无权接触的 hook 能力。"""


@dataclass(frozen=True, slots=True)
class HookSpec:
    """一条声明式 hook：在某个事件点，按匹配条件执行一个动作。"""

    event: str
    effect: str
    tool: str = "*"
    action: str = ""
    params: Mapping[str, Any] = field(default_factory=dict)
    message: str = ""

    def __post_init__(self) -> None:
        if self.event not in HOOK_EVENTS:
            raise PluginValidationError(f"unsupported hook event: {self.event}")
        if self.effect not in HOOK_EFFECTS:
            raise PluginValidationError(f"unsupported hook effect: {self.effect}")
        if not _valid_tool_pattern(self.tool):
            raise PluginValidationError(f"invalid hook tool pattern: {self.tool}")
        if self.action not in {"", "read", "execute"}:
            raise PluginValidationError(f"unsupported hook action: {self.action}")
        if self.event == "tool.post_invoke" and self.effect != "observe":
            raise PluginValidationError("tool.post_invoke only supports 'observe'")

    @property
    def resource(self) -> str:
        return self.event.split(".")[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "effect": self.effect,
            "tool": self.tool,
            "action": self.action,
            "params": dict(self.params),
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "HookSpec":
        return cls(
            event=str(payload.get("event", "")),
            effect=str(payload.get("effect", "")),
            tool=str(payload.get("tool", "*")),
            action=str(payload.get("action", "")),
            params=dict(payload.get("params") or {}),
            message=str(payload.get("message", "")),
        )


@dataclass(frozen=True, slots=True)
class PluginManifest:
    """一个插件的完整声明。"""

    key: str
    name: str
    version: str
    permissions: tuple[str, ...] = ()
    hooks: tuple[HookSpec, ...] = ()
    description: str = ""
    risk_level: int = 0

    def __post_init__(self) -> None:
        if not _KEY.match(self.key):
            raise PluginValidationError(
                "plugin key must be lower-case namespaced, e.g. acme.cost-guard"
            )
        if not self.name.strip():
            raise PluginValidationError("plugin name is required")
        if not _SEMVER.match(self.version):
            raise PluginValidationError("plugin version must be semver, e.g. 1.0.0")
        if not 0 <= self.risk_level <= 3:
            raise PluginValidationError("risk_level must be within 0..3")
        for permission in self.permissions:
            if not _PERMISSION.match(permission):
                raise PluginValidationError(
                    f"permission must look like '<resource>:<action>': {permission}"
                )
        for hook in self.hooks:
            self._assert_hook_permitted(hook)

    def _assert_hook_permitted(self, hook: HookSpec) -> None:
        required = _EFFECT_PERMISSION[hook.effect]
        granted = frozenset(self.permissions)
        if not (required & granted):
            raise PluginPermissionError(
                f"plugin {self.key} hook {hook.effect}@{hook.event} on '{hook.tool}' "
                f"requires one of {sorted(required)} but declares {sorted(granted) or ['<none>']}"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "version": self.version,
            "permissions": list(self.permissions),
            "hooks": [hook.to_dict() for hook in self.hooks],
            "description": self.description,
            "risk_level": self.risk_level,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PluginManifest":
        return cls(
            key=str(payload.get("key", "")),
            name=str(payload.get("name", "")),
            version=str(payload.get("version", "")),
            permissions=tuple(str(p) for p in payload.get("permissions") or ()),
            hooks=tuple(HookSpec.from_dict(h) for h in payload.get("hooks") or ()),
            description=str(payload.get("description", "")),
            risk_level=int(payload.get("risk_level", 0)),
        )

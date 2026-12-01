"""Plugin L1 hook 执行器。

在工具调用前后求值所有已启用插件的声明式 hook，产出统一的
:class:`HookOutcome`。这里是纯逻辑：不做任何 I/O，也不抛出异常，把「拒绝 /
附加审批 / 观测」都交给调用方（tool runtime）去落地，保证执行链的顺序仍然
是调用方说了算。

匹配语义：

* ``tool``：``*`` 匹配所有，``acme.*`` 匹配前缀，其余按精确名匹配；
* ``action``：空表示不限，否则必须等于实际动作（read / execute）；
* ``params``：声明为「子集匹配」——每个键都要出现在参数里且值相等。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from packages.plugin_runtime.manifest import PluginManifest


@dataclass(frozen=True, slots=True)
class HookDenial:
    plugin_key: str
    message: str


@dataclass(frozen=True, slots=True)
class HookObservation:
    plugin_key: str
    event: str
    tool: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "plugin_key": self.plugin_key,
            "event": self.event,
            "tool": self.tool,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class HookOutcome:
    """一次 hook 求值的汇总结果；``allowed`` 为 False 表示有插件拒绝。"""

    allowed: bool = True
    obligations: tuple[str, ...] = ()
    denials: tuple[HookDenial, ...] = ()
    observations: tuple[HookObservation, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "obligations": list(self.obligations),
            "denials": [{"plugin_key": d.plugin_key, "message": d.message} for d in self.denials],
            "observations": [o.to_dict() for o in self.observations],
        }


def _tool_matches(pattern: str, tool: str) -> bool:
    if pattern == "*":
        return True
    if pattern.endswith(".*"):
        return tool.startswith(pattern[:-1])
    return pattern == tool


def _params_match(declared: Mapping[str, Any], arguments: Mapping[str, Any]) -> bool:
    return all(key in arguments and arguments[key] == value for key, value in declared.items())


class PluginRuntime:
    """持有已启用插件，在事件点求值声明式 hook。"""

    def __init__(self, plugins: list[PluginManifest] | tuple[PluginManifest, ...] = ()) -> None:
        self._plugins = tuple(plugins)

    @property
    def plugins(self) -> tuple[PluginManifest, ...]:
        return self._plugins

    def pre_invoke(self, *, tool: str, action: str, arguments: Mapping[str, Any]) -> HookOutcome:
        denials: list[HookDenial] = []
        obligations: set[str] = set()
        observations: list[HookObservation] = []
        for plugin in self._plugins:
            for hook in plugin.hooks:
                if hook.event != "tool.pre_invoke":
                    continue
                if not self._hook_matches(hook, tool, action, arguments):
                    continue
                if hook.effect == "deny":
                    denials.append(HookDenial(plugin.key, hook.message))
                elif hook.effect == "require_approval":
                    obligations.add("human_approval_required")
                elif hook.effect == "observe":
                    observations.append(HookObservation(plugin.key, hook.event, tool, hook.message))
        return HookOutcome(
            allowed=not denials,
            obligations=tuple(sorted(obligations)),
            denials=tuple(denials),
            observations=tuple(observations),
        )

    def post_invoke(self, *, tool: str, action: str, arguments: Mapping[str, Any],
                    output: Any = None) -> HookOutcome:
        """执行后只观测：``deny`` / ``require_approval`` 已被清单校验禁止出现在
        post 阶段，这里不会再尝试改变执行结果。"""
        observations: list[HookObservation] = []
        for plugin in self._plugins:
            for hook in plugin.hooks:
                if hook.event != "tool.post_invoke":
                    continue
                if not self._hook_matches(hook, tool, action, arguments):
                    continue
                observations.append(HookObservation(plugin.key, hook.event, tool, hook.message))
        return HookOutcome(allowed=True, observations=tuple(observations))

    @staticmethod
    def _hook_matches(hook, tool: str, action: str, arguments: Mapping[str, Any]) -> bool:
        if not _tool_matches(hook.tool, tool):
            return False
        if hook.action and hook.action != action:
            return False
        return _params_match(hook.params, arguments)

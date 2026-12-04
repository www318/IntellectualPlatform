"""插件侧声明式 hook（PLG-09）。

与 L1（``packages.plugin_runtime``）同语义：

* 匹配：``tool`` 为 ``*`` 匹配全部、``acme.*`` 前缀匹配、其余精确匹配；
  ``action`` 为空不限；``params`` 为子集匹配（每个键都出现在 payload 且值相等）；
* 裁决优先级：``deny`` > ``require_approval`` > ``allow``（observe 不改变判定）。

两类 hook：

* **声明式**（``handler is None``）：无条件生效，序列化进清单（L1 直接消费）；
* **动态**（带 ``handler``）：只经 ``plugin.invoke_hook`` RPC 求值，不进清单——
  清单 hook 是无条件的，把带条件的裁决写进清单会让 L1 无条件拒绝所有调用。

handler 返回值归一化：``None`` → 静态 effect；``True`` → 静态 effect；
``False`` → allow（条件不满足）；``str`` → 该 effect；``dict`` → ``{effect, message}``。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

#: L1 对齐的 hook 事件面。
HOOK_EVENTS = ("tool.pre_invoke", "tool.post_invoke")

#: 可归一化的裁决。
EFFECTS = ("allow", "deny", "require_approval", "observe")

#: 裁决优先级（数值越大越优先）。
_PRIORITY = {"allow": 0, "observe": 0, "require_approval": 1, "deny": 2}

HookHandler = Callable[[Mapping[str, Any]], Any]


@dataclass(frozen=True, slots=True)
class HookDef:
    """一条 hook 声明；``handler`` 为空表示纯声明式。"""

    event: str
    effect: str = "observe"
    tool: str = "*"
    action: str = ""
    params: tuple[tuple[str, Any], ...] = ()
    message: str = ""
    handler: HookHandler | None = None

    def __post_init__(self) -> None:
        if self.event not in HOOK_EVENTS:
            raise ValueError(
                f"hook event must be one of {HOOK_EVENTS}: {self.event!r}",
            )
        if self.effect not in EFFECTS:
            raise ValueError(f"unsupported hook effect: {self.effect!r}")
        if not self.tool:
            raise ValueError("hook tool pattern must not be empty")

    @property
    def declarative(self) -> bool:
        """声明式 hook（进清单）；带 handler 的是动态裁决。"""
        return self.handler is None

    def matches(self, payload: Mapping[str, Any]) -> bool:
        tool = str(payload.get("tool", ""))
        pattern = self.tool
        if pattern != "*":
            if pattern.endswith(".*"):
                if not tool.startswith(pattern[:-1]):
                    return False
            elif pattern != tool:
                return False
        if self.action and payload.get("action") != self.action:
            return False
        return all(
            key in payload and payload[key] == value
            for key, value in self.params
        )

    def to_dict(self) -> dict[str, Any]:
        """清单形态（仅声明式字段；handler 不可序列化）。"""
        payload: dict[str, Any] = {
            "event": self.event,
            "effect": self.effect,
            "tool": self.tool,
        }
        if self.action:
            payload["action"] = self.action
        if self.params:
            payload["params"] = dict(self.params)
        if self.message:
            payload["message"] = self.message
        return payload


def normalize_verdict(value: Any, *, effect: str, message: str) -> dict[str, str]:
    """把 handler 返回值归一化为 ``{effect, message}``。"""
    if value is None or value is True:
        verdict_effect = effect
    elif value is False:
        verdict_effect = "allow"
    elif isinstance(value, str):
        verdict_effect = value
    elif isinstance(value, Mapping):
        verdict_effect = str(value.get("effect", effect))
        message = str(value.get("message", message))
    else:
        raise ValueError(f"unsupported hook verdict: {value!r}")
    if verdict_effect not in EFFECTS:
        raise ValueError(f"unsupported hook effect: {verdict_effect!r}")
    return {"effect": verdict_effect, "message": message}


def evaluate(
    hooks: Iterable[HookDef], *, event: str, payload: Mapping[str, Any],
) -> dict[str, str]:
    """求值一组 hook，返回 ``{effect, message}``（deny 最优先）。"""
    chosen = "allow"
    messages: list[str] = []
    for hook in hooks:
        if hook.event != event or not hook.matches(payload):
            continue
        raw = hook.handler(payload) if hook.handler is not None else None
        verdict = normalize_verdict(raw, effect=hook.effect, message=hook.message)
        if _PRIORITY[verdict["effect"]] > _PRIORITY[chosen]:
            chosen = verdict["effect"]
            messages = []
        if verdict["effect"] == chosen and verdict["message"]:
            if verdict["message"] not in messages:
                messages.append(verdict["message"])
    return {"effect": chosen, "message": "; ".join(messages)}

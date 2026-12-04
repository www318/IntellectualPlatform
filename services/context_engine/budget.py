"""整次模型调用的输入预算与按策略装箱。

与 ``bundle.py`` 的分区预算不同，这里处理的是**一次真实请求**：
模型窗口、输出预留、安全余量、协议与工具定义开销，最后才是历史、附件、
检索与工具结果可用的空间。

未知模型一律按保守默认值处理，不把 ``context_window=0`` 当作无限窗口；
估算基于字符折算（``estimate_tokens``），不是精确 tokenizer，因此结果必须
标注 ``estimate_method``，且不能用于计费。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .bundle import estimate_tokens

#: 已知窗口按“模型名包含关键字”匹配，最长关键字优先。
KNOWN_WINDOWS: dict[str, tuple[int, int]] = {
    "doubao-seed-1.6": (262_144, 32_768),
    "doubao-pro-256k": (262_144, 16_384),
    "doubao-pro-128k": (131_072, 16_384),
    "doubao-pro-32k": (32_768, 8_192),
    "doubao-lite-32k": (32_768, 4_096),
    "gpt-4o": (128_000, 16_384),
    "gpt-4.1": (1_047_576, 32_768),
    "claude-3-7-sonnet": (200_000, 8_192),
    "qwen-max": (32_768, 8_192),
}

#: 未登记模型的保守默认：宁可少放可选材料，也不让请求被提供商拒收。
DEFAULT_CONTEXT_WINDOW = 16_384
DEFAULT_MAX_OUTPUT = 2_048
DEFAULT_SAFE_MARGIN = 1_024


@dataclass(frozen=True, slots=True)
class ModelLimits:
    model: str
    context_window: int
    max_output: int
    safe_margin: int
    known: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "context_window": self.context_window,
            "max_output": self.max_output,
            "safe_margin": self.safe_margin,
            "known": self.known,
        }


def resolve_model_limits(
    model: str | None,
    *,
    context_window: int | None = None,
    max_output: int | None = None,
    safe_margin: int | None = None,
) -> ModelLimits:
    """解析模型窗口；显式配置优先，其次是已知模型表，最后是保守默认值。"""
    name = (model or "").strip()
    window: int | None = context_window if (context_window or 0) > 0 else None
    output: int | None = max_output if (max_output or 0) > 0 else None
    known = False
    lowered = name.lower()
    for key, (known_window, known_output) in sorted(
        KNOWN_WINDOWS.items(), key=lambda item: len(item[0]), reverse=True
    ):
        if key in lowered:
            window = window or known_window
            output = output or known_output
            known = True
            break
    resolved_window = window or DEFAULT_CONTEXT_WINDOW
    resolved_output = output or DEFAULT_MAX_OUTPUT
    if resolved_output >= resolved_window:
        resolved_output = max(256, resolved_window // 4)
    margin = safe_margin if safe_margin is not None else DEFAULT_SAFE_MARGIN
    return ModelLimits(
        model=name or "unknown",
        context_window=resolved_window,
        max_output=resolved_output,
        safe_margin=max(0, margin),
        known=known or bool(context_window or max_output),
    )


def available_input_budget(
    limits: ModelLimits,
    *,
    question_tokens: int,
    protocol_tokens: int = 0,
    tool_tokens: int = 0,
) -> int:
    """B = C - O - M - P - T - Q；可能为负，表示连必需内容都放不下。"""
    return (
        limits.context_window
        - limits.max_output
        - limits.safe_margin
        - max(0, protocol_tokens)
        - max(0, tool_tokens)
        - max(0, question_tokens)
    )


@dataclass(frozen=True, slots=True)
class BudgetItem:
    """待装箱的一项材料。``required`` 表示用户明确固定或必要约束。"""

    ref: str
    kind: str
    label: str = ""
    tokens: int = 0
    required: bool = False


@dataclass(slots=True)
class PackedItem:
    item: BudgetItem
    included: bool = True
    reason_code: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.item.ref,
            "kind": self.item.kind,
            "label": self.item.label,
            "status": "included" if self.included else "omitted",
            "reason_code": self.reason_code,
            "estimated_tokens": max(0, self.item.tokens),
        }


@dataclass(slots=True)
class PackResult:
    budget_tokens: int
    used_tokens: int
    items: list[PackedItem] = field(default_factory=list)
    required_exceeded: bool = False

    @property
    def included(self) -> list[PackedItem]:
        return [entry for entry in self.items if entry.included]

    @property
    def omitted(self) -> list[PackedItem]:
        return [entry for entry in self.items if not entry.included]

    def as_dict(self) -> dict[str, Any]:
        return {
            "budget_tokens": max(0, self.budget_tokens),
            "used_tokens": max(0, self.used_tokens),
            "required_exceeded": self.required_exceeded,
            "included": len(self.included),
            "omitted": len(self.omitted),
            "items": [entry.as_dict() for entry in self.items],
        }


def pack_by_policy(items: Iterable[BudgetItem], budget_tokens: int) -> PackResult:
    """必需项优先且不允许静默丢弃，可选项按顺序填满预算。

    必需项合计超过预算时返回 ``required_exceeded=True``，由调用方决定
    拒绝执行还是调整模型；这里不做“删掉必需材料继续跑”的决定。
    """
    ordered = list(items)
    remaining = max(0, budget_tokens)
    used = 0
    required_total = sum(max(0, entry.tokens) for entry in ordered if entry.required)
    required_exceeded = required_total > remaining
    result = PackResult(budget_tokens=max(0, budget_tokens), used_tokens=0, required_exceeded=required_exceeded)
    for entry in ordered:
        cost = max(0, entry.tokens)
        if entry.required:
            if cost > remaining:
                # 必需材料也放不下：明确标记，不伪装成已纳入。
                result.items.append(PackedItem(entry, included=False, reason_code="required_exceeds_budget"))
                continue
            remaining -= cost
            used += cost
            result.items.append(PackedItem(entry))
            continue
        if cost <= remaining:
            remaining -= cost
            used += cost
            result.items.append(PackedItem(entry))
        else:
            result.items.append(PackedItem(entry, included=False, reason_code="context_budget"))
    result.used_tokens = used
    return result


def measure_messages(messages: Sequence[Mapping[str, Any]]) -> int:
    """估算将要序列化的 messages 规模：只看正文与工具调用参数。"""
    total = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, Mapping):
                    text = part.get("text")
                    if isinstance(text, str):
                        total += estimate_tokens(text)
        for call in message.get("tool_calls") or []:
            if isinstance(call, Mapping):
                arguments = call.get("function", {}).get("arguments") if isinstance(call.get("function"), Mapping) else None
                if isinstance(arguments, str):
                    total += estimate_tokens(arguments)
    return total


def describe_limits(limits: ModelLimits, *, budget_tokens: int, measured_tokens: int) -> dict[str, Any]:
    """给快照用的统一计量说明；不承诺精确，只说明来源与方法。"""
    return {
        **limits.as_dict(),
        "budget_tokens": max(0, budget_tokens),
        "measured_tokens": max(0, measured_tokens),
        "exceeds_budget": measured_tokens > max(0, budget_tokens),
        "estimate_method": "chars_per_model",
    }

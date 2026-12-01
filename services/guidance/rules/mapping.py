"""guide slug → rule ids 的显式映射。

只列出离线快照中真实存在的 slug。空映射表示「规则包内有指南，但没有可确定
判定的规则」，安全类规则在快照中没有对应指南，因此 slug 用 ``""`` 表示。
映射用于给扫描结果回填 ``guide_hash`` 或对规则做解释，不参与规则匹配。
"""
from __future__ import annotations

#: 快照内每个 slug 对应的规则；空元组与注释说明为什么不映射。
GUIDE_RULES: dict[str, tuple[str, ...]] = {
    "native-dialog-and-top-layer": ("legacy.custom-modal",),
    "popover-api-for-tooltips": ("legacy.tooltip-title",),
    "focus-and-keyboard-accessibility": ("a11y.clickable-div",),
    "native-form-constraint-validation": ("a11y.input-without-label",),
    "view-transitions-for-navigation": ("a11y.no-reduced-motion",),
    # 容器查询是正向实现建议，没有可确定判定的反模式。
    "container-queries-for-components": (),
    "image-loading-and-priority": (
        "perf.img-no-dimensions",
        "perf.img-no-lazy",
        "perf.img-no-fetchpriority",
    ),
    # 颜色与暗色模式无法用保守正则判定对错，不映射。
    "oklch-color-and-dark-mode": (),
    # ``""`` 不是真实 slug：安全类规则没有对应指南，仅作返回值占位。
    "": (),
}

#: 规则 → 指南；规则声明为空 slug 时返回空字符串。
RULE_GUIDES: dict[str, str] = {
    rule_id: slug for slug, rule_ids in GUIDE_RULES.items() for rule_id in rule_ids
}


def rules_for_guide(slug: str) -> tuple[str, ...]:
    """某篇指南关联的规则 id；未知 slug 返回空元组。"""
    return GUIDE_RULES.get(slug, ())


def guide_for_rule(rule_id: str) -> str:
    """某条规则关联的指南 slug；没有对应指南时返回空字符串。"""
    return RULE_GUIDES.get(rule_id, "")

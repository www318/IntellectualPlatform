"""中文查询到英文技术词的扩展。

指南正文以英文为主，中文问题里的「弹窗」无法直接命中「dialog」。这里维护一份
小型、可审查的映射：``expand`` 只返回扩展出的英文 token，不改变原始查询分词，
评分公式与排序仍然只看 token 集合，因此结果稳定且可解释。
"""
from __future__ import annotations

#: 中文键 → 英文技术词。按 spec §6.2 的表格为下限，补充常见 Web 组件与样式词。
SYNONYMS: dict[str, tuple[str, ...]] = {
    "弹窗": ("dialog", "modal"),
    "对话框": ("dialog", "modal"),
    "提示框": ("popover", "tooltip"),
    "浮层": ("popover", "overlay"),
    "弹出层": ("popover", "dialog"),
    "下拉菜单": ("dropdown", "menu", "popover"),
    "页面转场": ("view transition", "animation"),
    "视图过渡": ("view transition", "transition"),
    "过渡": ("transition", "animation"),
    "容器查询": ("container query",),
    "暗色模式": ("dark mode", "color scheme"),
    "表单验证": ("form validation", "constraint validation"),
    "滚动动画": ("scroll-driven animation",),
    "无障碍": ("accessibility", "aria"),
    "可访问性": ("accessibility", "aria"),
    "焦点": ("focus",),
    "键盘": ("keyboard",),
    "图片加载": ("image loading", "lazy loading", "fetchpriority"),
    "图片懒加载": ("lazy loading", "fetchpriority"),
    "颜色": ("oklch", "color space"),
    "渐变": ("gradient",),
    "阴影": ("shadow", "box-shadow"),
    "圆角": ("border radius", "rounding"),
    "布局": ("layout",),
    "网格": ("grid", "layout"),
    "弹性布局": ("flexbox", "flex"),
    "响应式": ("responsive", "media query"),
    "选择器": ("selector", "css"),
    "字体": ("font", "typography"),
    "骨架屏": ("skeleton", "loading"),
}

#: 最长键优先：避免「图片加载」被「图片懒加载」截断后又重复扩展一次。
_ORDERED_KEYS = tuple(sorted(SYNONYMS, key=lambda key: (-len(key), key)))

_EXPANSIONS: dict[str, tuple[str, ...]] = {
    key: tuple(token for value in values for token in value.lower().split())
    for key, values in SYNONYMS.items()
}

#: 所有扩展 token（小写、已按空格拆分），供测试校验词表形态。
SYNONYM_TERMS: frozenset[str] = frozenset(
    token for tokens in _EXPANSIONS.values() for token in tokens
)


def expand(text: str) -> set[str]:
    """返回查询文本命中的中文键所对应的英文 token。"""
    source = (text or "").lower()
    if not source:
        return set()
    expanded: set[str] = set()
    remaining = source
    for key in _ORDERED_KEYS:
        if key in remaining:
            expanded.update(_EXPANSIONS[key])
            remaining = remaining.replace(key, " ")
    return expanded

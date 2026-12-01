"""无障碍模式：可点击 div、缺标签的输入框与未处理动效偏好。"""
from __future__ import annotations

import re

from services.guidance.rules import WEB_FILE_GLOBS, Rule

#: div 带 onclick 却在同一标签内没有 role / tabindex；属性可以跨行。
_CLICKABLE_DIV = re.compile(
    r"<div\b(?![^>]*\b(?:role|tabindex)\s*=)[^>]*\bonclick\s*=",
    re.IGNORECASE,
)

#: 需要标签的输入框；hidden / 按钮类 input 不要求 label。
_INPUT_WITHOUT_LABEL = re.compile(
    r"<input\b"
    r"(?![^>]*\b(?:aria-label|aria-labelledby)\s*=)"
    r"(?![^>]*\btype\s*=\s*[\"']?(?:hidden|submit|button|reset|image)\b)"
    r"[^>]*>",
    re.IGNORECASE,
)
_LABEL_ELEMENT = re.compile(r"<label\b", re.IGNORECASE)

#: ``transition:`` 与 ``@keyframes`` 都可能造成无法关闭的动画。
_MOTION = re.compile(r"@keyframes\b|\btransition\s*:", re.IGNORECASE)
_REDUCED_MOTION = re.compile(r"prefers-reduced-motion", re.IGNORECASE)

RULES: tuple[Rule, ...] = (
    Rule(
        id="a11y.clickable-div",
        kind="a11y",
        guide_slug="focus-and-keyboard-accessibility",
        file_globs=WEB_FILE_GLOBS,
        pattern=_CLICKABLE_DIV,
        severity="error",
        message="检测到可点击的 <div>，同一标签内没有 role 或 tabindex",
        fix_hint="优先改用 <button>；确需 div 时补 role=\"button\"、tabindex=\"0\" 与键盘事件",
    ),
    Rule(
        id="a11y.input-without-label",
        kind="a11y",
        guide_slug="native-form-constraint-validation",
        file_globs=WEB_FILE_GLOBS,
        pattern=_INPUT_WITHOUT_LABEL,
        severity="warning",
        message="检测到缺少标签的 <input>，文件内没有 <label> 且无 aria-label / aria-labelledby",
        fix_hint="用 <label for> 关联输入框，或补 aria-label / aria-labelledby",
        absent_patterns=(_LABEL_ELEMENT,),
    ),
    Rule(
        id="a11y.no-reduced-motion",
        kind="a11y",
        guide_slug="view-transitions-for-navigation",
        file_globs=WEB_FILE_GLOBS,
        pattern=_MOTION,
        severity="warning",
        message="检测到动画或过渡，文件未处理 prefers-reduced-motion",
        fix_hint="用 prefers-reduced-motion 媒体查询降级为即时切换",
        absent_patterns=(_REDUCED_MOTION,),
    ),
)

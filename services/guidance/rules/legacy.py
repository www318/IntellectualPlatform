"""Legacy 模式：手写遮罩弹窗与用 title 充当 tooltip。"""
from __future__ import annotations

import re

from services.guidance.rules import WEB_FILE_GLOBS, Rule

#: role="dialog" 只说明语义，真正要拦的是「没有原生 <dialog> 时手搭遮罩」。
_CUSTOM_MODAL = re.compile(r"""role\s*=\s*["']dialog["']""", re.IGNORECASE)
_NATIVE_DIALOG = re.compile(r"<dialog\b", re.IGNORECASE)

#: title 属性承载提示文本；有任一 popover 用法即视为已迁移。
_TITLE_ATTR = re.compile(r"""\btitle\s*=\s*["'][^"'\n]+["']""", re.IGNORECASE)
_POPOVER = re.compile(r"\bpopover\b", re.IGNORECASE)

RULES: tuple[Rule, ...] = (
    Rule(
        id="legacy.custom-modal",
        kind="legacy",
        guide_slug="native-dialog-and-top-layer",
        file_globs=WEB_FILE_GLOBS,
        pattern=_CUSTOM_MODAL,
        severity="warning",
        message="检测到手写遮罩弹窗（role=\"dialog\" 且文件未使用原生 <dialog>）",
        fix_hint="优先使用原生 <dialog> 与 top layer，配合 showModal()、::backdrop 与 inert",
        absent_patterns=(_NATIVE_DIALOG,),
    ),
    Rule(
        id="legacy.tooltip-title",
        kind="legacy",
        guide_slug="popover-api-for-tooltips",
        file_globs=WEB_FILE_GLOBS,
        pattern=_TITLE_ATTR,
        severity="warning",
        message="检测到用 title 属性承载提示（文件未使用 popover）",
        fix_hint="改用 Popover API 并用 aria-describedby 关联触发器，title 仅作最后兜底",
        absent_patterns=(_POPOVER,),
    ),
)

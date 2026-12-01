"""安全模式：危险的 HTML 注入与外链 opener 泄漏。

离线快照中没有专门覆盖这两类问题的指南，``guide_slug`` 留空表示规则包内
没有可映射的指南；规则仍然可独立报告。
"""
from __future__ import annotations

import re

from services.guidance.rules import WEB_FILE_GLOBS, Rule

_DANGEROUS_HTML = re.compile(r"dangerouslySetInnerHTML", re.IGNORECASE)
_SANITIZER = re.compile(r"DOMPurify|sanitize", re.IGNORECASE)

#: target="_blank" 所在标签必须同时声明 rel noopener / noreferrer。
_BLANK_TARGET = re.compile(
    r"<[a-zA-Z][a-zA-Z0-9:-]*\b"
    r"(?![^>]*\brel\s*=\s*[\"'][^\"']*(?:noopener|noreferrer))"
    r"[^>]*\btarget\s*=\s*[\"']_blank[\"'][^>]*>",
    re.IGNORECASE,
)

RULES: tuple[Rule, ...] = (
    Rule(
        id="security.dangerous-html",
        kind="security",
        guide_slug="",
        file_globs=WEB_FILE_GLOBS,
        pattern=_DANGEROUS_HTML,
        severity="error",
        message="检测到 dangerouslySetInnerHTML，文件未使用 DOMPurify 或 sanitize",
        fix_hint="避免注入原始 HTML；确需渲染时先用 DOMPurify 等库净化",
        absent_patterns=(_SANITIZER,),
    ),
    Rule(
        id="security.blank-target",
        kind="security",
        guide_slug="",
        file_globs=WEB_FILE_GLOBS,
        pattern=_BLANK_TARGET,
        severity="warning",
        message="检测到 target=\"_blank\" 且同一标签没有 rel=\"noopener\" / \"noreferrer\"",
        fix_hint="为新窗口链接补 rel=\"noopener noreferrer\"",
    ),
)

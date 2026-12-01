"""触发引擎：判断一次任务是否需要检索现代 Web 规范。

纯函数、无数据库、无模型调用。设计取向是 precision over recall：只有明确的
前端信号才触发，后端 / 数据类问题不应因为共用的「接口」「组件」等词被动注入
Web 规范。阈值与权重见 spec §7.1。
"""
from __future__ import annotations

import re
from collections.abc import Sequence

from services.guidance.models import TriggerDecision

THRESHOLD = 4

_FRONTEND_EXTENSIONS = (".html", ".css", ".scss", ".tsx", ".jsx", ".vue", ".svelte", ".astro")
_BACKEND_EXTENSIONS = (".py", ".go", ".java", ".sql")

_ZH_FRONTEND_WORDS = (
    "页面", "组件", "样式", "弹窗", "表单", "动画", "无障碍", "焦点", "暗色", "响应式",
)
_EN_TECH_WORDS = ("css", "html", "react", "vue", "svelte", "aria", "dialog", "popover", "oklch", "vite")
_BACKEND_QUESTION_MARKERS = ("数据库索引", "接口签名", "服务端")
_NON_FRONTEND_MARKERS = ("纯问答", "数据分析", "文档总结")
_EXPLICIT_MARKERS = ("现代 web 规范", "最佳实践", "best practice")


def decide(
    question: str,
    *,
    paths: Sequence[str] = (),
    technologies: Sequence[str] = (),
    environment: str = "web",
    explicit: bool = False,
) -> TriggerDecision:
    text = (question or "").lower()
    raw = question or ""
    score = 0
    reasons: list[str] = []

    if explicit or any(marker in text for marker in _EXPLICIT_MARKERS):
        score += 10
        reasons.append("explicit_request")

    extensions = _distinct_extensions(paths)
    frontend_extensions = [ext for ext in extensions if ext in _FRONTEND_EXTENSIONS]
    if frontend_extensions:
        score += min(4 * len(frontend_extensions), 8)
        reasons.extend(f"path:{ext}" for ext in frontend_extensions)

    zh_hits = [word for word in _ZH_FRONTEND_WORDS if word in raw]
    if zh_hits:
        score += min(3 * len(zh_hits), 9)
        reasons.extend(f"zh:{word}" for word in zh_hits)

    en_hits = [word for word in _EN_TECH_WORDS if _word_match(word, text)]
    if en_hits:
        score += min(3 * len(en_hits), 9)
        reasons.extend(f"tech:{word}" for word in en_hits)

    if technologies:
        score += 3
        reasons.append("tech_param")

    backend_extensions = [ext for ext in extensions if ext in _BACKEND_EXTENSIONS]
    backend_markers = [marker for marker in _BACKEND_QUESTION_MARKERS if marker in raw]
    if backend_extensions or backend_markers:
        score -= 4
        reasons.append("backend_signal")

    frontend_signal = bool(frontend_extensions or zh_hits or en_hits or technologies or explicit)
    non_frontend = [marker for marker in _NON_FRONTEND_MARKERS if marker in raw]
    if non_frontend and not frontend_signal:
        score -= 3
        reasons.append("non_frontend")

    normalized_technologies = tuple(
        sorted({tech.strip().lower() for tech in technologies if tech and tech.strip()})
    )
    return TriggerDecision(
        triggered=score >= THRESHOLD,
        score=score,
        reasons=tuple(reasons),
        technologies=normalized_technologies,
        environment=environment or "web",
        explicit=bool(explicit or "explicit_request" in reasons),
    )


def _distinct_extensions(paths: Sequence[str]) -> list[str]:
    found: list[str] = []
    for path in paths:
        lowered = (path or "").lower()
        for extension in _FRONTEND_EXTENSIONS + _BACKEND_EXTENSIONS:
            if lowered.endswith(extension) and extension not in found:
                found.append(extension)
    return found


def _word_match(word: str, text: str) -> bool:
    """英文技术词用词边界匹配，避免 ``aria`` 命中 ``variant`` 之类的子串。"""
    pattern = rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])"
    return re.search(pattern, text) is not None

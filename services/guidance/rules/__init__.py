"""确定性检查规则包与注册表。

P0/P1 只做正则文本匹配，不引入 JS/TS AST 解析器；规则必须保守，宁可漏报。
上游无法确定判定的模式不移植，原因记录在 ``mapping.py`` 的空映射里。
本包导入时不连接数据库、不访问网络、不读环境变量。
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from typing import Literal

#: 规则统一覆盖的源文件扩展名；确切匹配由各规则的 ``file_globs`` 决定。
WEB_FILE_GLOBS: tuple[str, ...] = (
    "*.html",
    "*.htm",
    "*.js",
    "*.jsx",
    "*.ts",
    "*.tsx",
    "*.vue",
    "*.svelte",
    "*.astro",
    "*.css",
    "*.scss",
)

#: 只扫描文本文件；命中即跳过，避免把二进制当成源码。
BINARY_EXTENSIONS = frozenset({
    ".avif", ".bmp", ".class", ".dll", ".dylib", ".eot", ".exe", ".gif", ".gz",
    ".ico", ".jpeg", ".jpg", ".mov", ".mp3", ".mp4", ".otf", ".pdf", ".png",
    ".pyc", ".rar", ".so", ".tar", ".ttf", ".wav", ".webp", ".woff", ".woff2",
    ".zip", ".7z",
})

#: 构建产物与依赖目录不参与扫描。
SKIP_DIRECTORIES = frozenset({"node_modules", "dist", "build", ".git"})


@dataclass(frozen=True, slots=True)
class Rule:
    """一条静态检查规则；``pattern`` 必须是已编译的正则。"""

    id: str
    kind: Literal["legacy", "a11y", "security", "perf"]
    guide_slug: str
    file_globs: tuple[str, ...]
    pattern: re.Pattern[str]
    severity: Literal["error", "warning", "info"]
    message: str
    fix_hint: str
    max_hits_per_file: int = 1
    #: 文件命中任一正则即跳过本规则，用于「文件里已有原生实现」这类保守判断。
    absent_patterns: tuple[re.Pattern[str], ...] = ()


def is_scannable(path: str) -> bool:
    """路径是否值得扫描：跳过目录、二进制扩展名与空路径。"""
    normalized = (path or "").replace("\\", "/").strip().lower()
    if not normalized:
        return False
    if any(part in SKIP_DIRECTORIES for part in normalized.split("/")):
        return False
    name = normalized.rsplit("/", 1)[-1]
    extension = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    return extension not in BINARY_EXTENSIONS


def rules_for(path: str) -> tuple[Rule, ...]:
    """返回适用该路径的规则；``*.html`` 同时匹配完整路径与文件名。"""
    normalized = (path or "").replace("\\", "/").strip().lower()
    name = normalized.rsplit("/", 1)[-1]
    return tuple(
        rule
        for rule in RULES
        if any(
            fnmatch.fnmatch(name, glob) or fnmatch.fnmatch(normalized, glob)
            for glob in rule.file_globs
        )
    )


from services.guidance.rules import a11y, legacy, perf, security  # noqa: E402

RULES: tuple[Rule, ...] = (*legacy.RULES, *a11y.RULES, *security.RULES, *perf.RULES)

__all__ = [
    "BINARY_EXTENSIONS",
    "RULES",
    "Rule",
    "SKIP_DIRECTORIES",
    "WEB_FILE_GLOBS",
    "is_scannable",
    "rules_for",
]

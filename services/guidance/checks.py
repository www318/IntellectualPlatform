"""确定性静态检查：规则匹配、行号、去重、截断与报告契约。

这是一个启发式检查器：只匹配规则包中的确定性模式，不读取数据库、不访问
网络、不解析 AST，也不给「审计通过」的结论。调用方（HTTP 路由、内置工具、
运行后钩子）负责决定如何呈现结果。
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from services.guidance.models import GuidanceFinding, GuidanceReport
from services.guidance.rules import Rule, is_scannable, rules_for

#: 单次报告的发现上限；超出按 severity 排序后截断。
MAX_FINDINGS = 100
#: 报告里单条摘要的最大长度，避免把整行源码带进事件。
EXCERPT_CHARS = 160

#: 报告固定说明；不是「审计通过」。
BASE_LIMITS = "静态启发式检查，仅覆盖规则包中的确定性模式，不是完整代码审计"
TAURI_LIMITS = "；目标为 Tauri/WebView：兼容性需按实际 WebKit/WebView2 版本验证"

_SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}

_FENCE = re.compile(
    r"^[ \t]*```([^\n`]*)\n(.*?)^[ \t]*```[ \t]*$",
    re.MULTILINE | re.DOTALL,
)

#: fenced code block 的语言标记 → 文件扩展名；未收录的语言当作 Markdown。
_LANG_EXTENSIONS = {
    "html": "html",
    "htm": "htm",
    "js": "js",
    "javascript": "js",
    "jsx": "jsx",
    "ts": "ts",
    "typescript": "ts",
    "tsx": "tsx",
    "vue": "vue",
    "svelte": "svelte",
    "astro": "astro",
    "css": "css",
    "scss": "scss",
    "json": "json",
    "md": "md",
    "markdown": "md",
}


def fenced_code_blocks(markdown: str) -> list[dict]:
    """提取 Markdown 中的 ``` 代码块；路径按语言推断，形如 ``answer-1.tsx``。

    没有语言标记的代码块按 ``.md`` 命名，因此不会被 Web 规则命中，避免把
    伪代码当成真实源码误报。
    """
    if not isinstance(markdown, str) or "```" not in markdown:
        return []

    blocks: list[dict] = []
    index = 0
    for match in _FENCE.finditer(markdown):
        info = (match.group(1) or "").strip().split()
        language = info[0].lower() if info else ""
        body = match.group(2)
        if not body.strip():
            continue
        index += 1
        extension = _LANG_EXTENSIONS.get(language, "md")
        blocks.append({"path": f"answer-{index}.{extension}", "content": body})
    return blocks


def verify(
    files: Sequence[Mapping[str, str]],
    *,
    environment: str = "web",
    release_id: str = "",
) -> GuidanceReport:
    """对传入文件做确定性检查；同一输入始终得到同一报告。"""
    findings: list[GuidanceFinding] = []
    seen: set[tuple[str, str, int, str]] = set()
    summary: dict[str, int] = {"error": 0, "warning": 0, "info": 0}
    scanned_files = 0
    scanned_chars = 0

    for item in files or ():
        if not isinstance(item, Mapping):
            continue
        path = str(item.get("path") or "")
        content = item.get("content")
        if not isinstance(content, str) or not is_scannable(path):
            continue
        scanned_files += 1
        scanned_chars += len(content)

        for rule in rules_for(path):
            try:
                hits = _scan_rule(rule, path, content, seen, findings)
            except Exception:  # noqa: BLE001 - 单条规则异常不拖垮整次检查
                summary["rule_error"] = summary.get("rule_error", 0) + 1
                continue
            for severity in hits:
                summary[severity] += 1

    findings.sort(
        key=lambda finding: (
            _SEVERITY_RANK.get(finding.severity, len(_SEVERITY_RANK)),
            finding.file,
            finding.line,
            finding.rule_id,
        )
    )
    truncated = len(findings) > MAX_FINDINGS
    if truncated:
        findings = findings[:MAX_FINDINGS]
        summary["truncated"] = True

    return GuidanceReport(
        release_id=str(release_id or ""),
        environment=str(environment or "web"),
        scanned={
            "files": scanned_files,
            "code_blocks": 0,
            "chars": scanned_chars,
        },
        summary=summary,
        findings=tuple(findings),
        limits=_limits(environment),
    )


def _scan_rule(
    rule: Rule,
    path: str,
    content: str,
    seen: set[tuple[str, str, int, str]],
    findings: list[GuidanceFinding],
) -> list[str]:
    """应用一条规则；返回本次新增发现的 severity 列表。"""
    if any(pattern.search(content) for pattern in rule.absent_patterns):
        return []

    severities: list[str] = []
    hits = 0
    for match in rule.pattern.finditer(content):
        if hits >= max(1, rule.max_hits_per_file):
            break
        hits += 1
        line = content.count("\n", 0, match.start()) + 1
        excerpt = _excerpt(content, match.start(), match.end())
        key = (rule.id, path, line, excerpt)
        if key in seen:
            continue
        seen.add(key)
        findings.append(
            GuidanceFinding(
                rule_id=rule.id,
                kind=rule.kind,
                severity=rule.severity,
                guide_slug=rule.guide_slug,
                guide_hash="",
                file=path,
                line=line,
                excerpt=excerpt,
                message=rule.message,
                fix_hint=rule.fix_hint,
            )
        )
        severities.append(rule.severity)
    return severities


def _excerpt(content: str, start: int, end: int) -> str:
    line_start = content.rfind("\n", 0, start) + 1
    line_end = content.find("\n", end)
    if line_end < 0:
        line_end = len(content)
    text = re.sub(r"\s+", " ", content[line_start:line_end]).strip()
    if len(text) > EXCERPT_CHARS:
        text = text[:EXCERPT_CHARS] + "…"
    return text


def _limits(environment: str) -> str:
    limits = BASE_LIMITS
    if str(environment or "").strip().lower().startswith("tauri-"):
        limits += TAURI_LIMITS
    return limits

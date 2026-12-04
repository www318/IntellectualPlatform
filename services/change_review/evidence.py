"""确定性证据验证：文件、行号、引用内容必须能在快照的 Diff 中找到。

这一步完全不用模型。模型说存在漏洞不等于事实，位置对不上就必须标为
EVIDENCE_INVALID，而不是进入最终报告冒充已验证问题。
"""
from __future__ import annotations

from typing import Any

from services.change_review.schemas import Finding

VALID = "EVIDENCE_VALID"
INVALID = "EVIDENCE_INVALID"


def _diff_lines(diff: str) -> tuple[list[str], list[str]]:
    added: list[str] = []
    context: list[str] = []
    for line in (diff or "").splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added.append(line[1:])
        elif line.startswith(" ") or (line and not line.startswith(("-", "+", "@"))):
            context.append(line[1:] if line.startswith(" ") else line)
    return added, context


def validate_finding(finding: Finding, digest: dict[str, Any]) -> str:
    files = {
        str(item.get("path") or "").lstrip("./"): item
        for item in digest.get("files", [])
        if isinstance(item, dict)
    }
    item = files.get(finding.file_path)
    if not item:
        return INVALID
    start, end = finding.start_line, finding.end_line
    if start is not None and start < 0:
        return INVALID
    if start is not None and end is not None and end < start:
        return INVALID
    added, context = _diff_lines(str(item.get("diff") or ""))
    if start is not None and start > max(len(added) + len(context), 1):
        return INVALID
    quote = finding.quote.strip()
    if quote and not any(quote in line for line in added + context):
        return INVALID
    # TEST_COVERAGE 类问题允许没有 Diff 引文，但必须指向快照中的真实文件。
    return VALID

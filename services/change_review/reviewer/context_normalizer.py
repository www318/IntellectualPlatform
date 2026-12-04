"""Finding 归一化与证据链定位（确定性，无语义裁决）。

规则（B3-02-04/05）：
- 归一化只做结构层面的收敛（路径、行号、词表大小写），**不**做语义去重、
  **不**改写 severity/description——原始 Finding 是冻结事实；
- 证据与结论分离：``ContextEvidence`` 只陈述「快照里能定位到什么」，
  结论留给 Reviewer；引文必须能在不可变 Diff 快照中落位；
- ``source_status`` 是证据链的定位状态（VALID/PARTIALLY_VALID/INVALID/MISSING），
  与 finding 级 ``EVIDENCE_VALID/EVIDENCE_INVALID`` 词表并行，不互相覆盖。
"""
from __future__ import annotations

from typing import Any

from services.change_review.evidence import _diff_lines
from services.change_review.reviewer.models import (
    ContextEvidence,
    ReviewerFinding,
    SourceStatus,
)


def normalize_findings(findings: list[ReviewerFinding]) -> list[ReviewerFinding]:
    """结构归一化：路径去前缀、行号规范化、词表大写；内容原样保留。"""
    for finding in findings:
        finding.file_path = (finding.file_path or "").strip().lstrip("./")
        finding.category = (finding.category or "").strip().upper()
        finding.severity = (finding.severity or "").strip().upper()
        finding.verification_status = (finding.verification_status or "").strip().upper()
        if finding.start_line is not None and finding.start_line < 0:
            finding.start_line = None
        if finding.end_line is not None and finding.end_line < 0:
            finding.end_line = None
        if (
            finding.start_line is not None
            and finding.end_line is not None
            and finding.end_line < finding.start_line
        ):
            finding.end_line = finding.start_line
    return findings


def link_evidence(
    findings: list[ReviewerFinding],
    snapshot: dict[str, Any],
    excerpt_keys: dict[str, int],
) -> None:
    """为每个 Finding 构建证据链并推导 source_status。

    - 证据来源：finding 行的定位字段 + ``evidence`` JSONB（两者一致时合并）；
    - 引文定位：``quote`` 必须是 Diff 增量/上下文行的子串才算 VALID；
    - 摘录关联：``excerpt_keys``（finding_id -> 摘录下标），找不到为 -1。
    """
    files = {
        str(item.get("path") or "").lstrip("./"): item
        for item in snapshot.get("files", [])
    }
    for finding in findings:
        entries = _evidence_entries(finding)
        best = SourceStatus.MISSING
        for entry in entries:
            status = _locate(entry, files)
            entry.source_status = status.value
            entry.excerpt_index = excerpt_keys.get(finding.finding_id, -1)
            if _rank(status) < _rank(best):
                best = status
            finding.evidence.append(entry)
        finding.source_status = best.value


def _evidence_entries(finding: ReviewerFinding) -> list[ContextEvidence]:
    entries: list[ContextEvidence] = []
    seen: set[tuple[str, int | None, int | None, str]] = set()

    def _add(file_path: str, start: int | None, end: int | None, quote: str, etype: str):
        key = (file_path, start, end, quote)
        if key in seen:
            return
        seen.add(key)
        entries.append(
            ContextEvidence(
                file_path=(file_path or "").strip().lstrip("./"),
                start_line=start,
                end_line=end,
                quote=quote or "",
                evidence_type=etype,
            )
        )

    if finding.file_path or finding.quote:
        _add(
            finding.file_path,
            finding.start_line,
            finding.end_line,
            finding.quote,
            "finding",
        )
    raw = finding.evidence_raw or {}
    if raw:
        _add(
            str(raw.get("file") or ""),
            int(raw["start_line"]) if raw.get("start_line") is not None else None,
            int(raw["end_line"]) if raw.get("end_line") is not None else None,
            str(raw.get("quote") or ""),
            "finding_evidence",
        )
        # evidence JSONB 兼容多条证据：{"items": [{...}, ...]}。
        for item in raw.get("items") or []:
            if not isinstance(item, dict):
                continue
            _add(
                str(item.get("file") or ""),
                int(item["start_line"]) if item.get("start_line") is not None else None,
                int(item["end_line"]) if item.get("end_line") is not None else None,
                str(item.get("quote") or ""),
                "finding_evidence",
            )
    return entries


def _locate(entry: ContextEvidence, files: dict[str, Any]) -> SourceStatus:
    item = files.get(entry.file_path)
    if not entry.file_path:
        return SourceStatus.MISSING
    if not item:
        return SourceStatus.INVALID
    added, context = _diff_lines(str(item.get("diff") or ""))
    lines = added + context
    start, end = entry.start_line, entry.end_line
    range_ok = True
    if start is not None and start < 0:
        range_ok = False
    if start is not None and end is not None and end < start:
        range_ok = False
    if start is not None and start > max(len(lines), 1):
        range_ok = False
    quote = (entry.quote or "").strip()
    quote_ok = bool(quote) and any(quote in line for line in lines)
    if quote and not quote_ok:
        # 引文对不上快照：有定位字段说明部分可核，纯引文错误则为 INVALID。
        return SourceStatus.PARTIALLY_VALID if (start is not None and range_ok) else SourceStatus.INVALID
    if quote_ok and range_ok:
        return SourceStatus.VALID
    if start is not None and range_ok:
        return SourceStatus.PARTIALLY_VALID
    if not quote and start is None:
        return SourceStatus.MISSING
    return SourceStatus.PARTIALLY_VALID


def _rank(status: SourceStatus) -> int:
    return {
        SourceStatus.VALID: 0,
        SourceStatus.PARTIALLY_VALID: 1,
        SourceStatus.INVALID: 2,
        SourceStatus.MISSING: 3,
    }[status]


def attach_conflicts(findings: list[ReviewerFinding], conflicts: list) -> None:
    """把冲突组 id 回填到成员 Finding；同对 Finding 的多组冲突全部保留。"""
    index = {f.finding_id: f for f in findings}
    for group in conflicts:
        for member in group.members:
            target = index.get(member.get("findingId", ""))
            if target is not None and group.conflict_group_id not in target.conflict_group_ids:
                target.conflict_group_ids.append(group.conflict_group_id)

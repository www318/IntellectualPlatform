"""冲突组的确定性解决建议。

只给结论建议，不做语义裁决；最终判定留给 Reviewer（Batch 3）和人工。
"""
from __future__ import annotations

from services.change_review.conflict.models import ConflictGroup

# 冲突类型 -> (resolution, status, reason 模板)
_RULES = {
    "DUPLICATE": ("merge", "resolved", "同一根因被多个 Agent 报告，保留最高严重度作为主 Finding"),
    "SEVERITY_CONFLICT": ("needs_review", "open", "严重度跨度较大，需人工或 Reviewer 复核"),
    "CATEGORY_CONFLICT": ("needs_review", "open", "分类不一致，需统一归类"),
    "EVIDENCE_CONFLICT": ("needs_review", "open", "证据引用不一致，需核对 Diff 位置"),
    "VERDICT_CONFLICT": ("needs_review", "open", "证据验证结论互相矛盾，需复核"),
}


def resolve_groups(groups: list[ConflictGroup]) -> list[ConflictGroup]:
    for group in groups:
        resolution, status, reason = _RULES.get(
            group.conflict_type, ("needs_review", "open", "未识别的冲突类型")
        )
        group.resolution = resolution
        group.status = status
        group.resolution_reason = (
            f"{reason}（成员：{'、'.join(group.finding_ids())}）"
        )
    return groups

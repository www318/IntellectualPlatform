"""Finding 去重：保留原始发现，同时生成规范问题用于报告。"""
from __future__ import annotations

from typing import Iterable

from services.change_review.schemas import (
    SEVERITY_ORDER,
    Finding,
    canonical_key,
)


def deduplicate(findings: Iterable[Finding]) -> list[Finding]:
    groups: dict[str, list[Finding]] = {}
    for finding in findings:
        groups.setdefault(canonical_key(finding), []).append(finding)

    merged: list[Finding] = []
    for items in groups.values():
        lead = max(
            items,
            key=lambda item: (
                SEVERITY_ORDER.get(item.severity, 0),
                item.confidence,
                len(item.description),
            ),
        )
        sources = sorted({f"[{item.file_path}]" for item in items if item.file_path})
        merged.append(
            lead.model_copy(
                update={
                    "description": lead.description
                    + (f" 相关位置：{'、'.join(sources)}" if len(sources) > 1 else ""),
                    "confidence": round(max(item.confidence for item in items), 3),
                }
            )
        )
    return sorted(
        merged,
        key=lambda item: (
            -SEVERITY_ORDER.get(item.severity, 0),
            -item.confidence,
            item.file_path,
            item.title,
        ),
    )

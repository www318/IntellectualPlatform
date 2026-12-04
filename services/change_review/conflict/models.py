"""冲突组数据结构。"""
from __future__ import annotations

from dataclasses import dataclass, field

CONFLICT_TYPES = {
    "DUPLICATE",
    "SEVERITY_CONFLICT",
    "VERDICT_CONFLICT",
    "EVIDENCE_CONFLICT",
    "CATEGORY_CONFLICT",
}


@dataclass
class ConflictMember:
    finding_id: str
    role: str = "member"  # lead / member / disputed


@dataclass
class ConflictGroup:
    conflict_type: str
    members: list[ConflictMember] = field(default_factory=list)
    canonical_finding_id: str | None = None
    status: str = "open"
    resolution: str = ""
    resolution_reason: str = ""

    def finding_ids(self) -> list[str]:
        return [member.finding_id for member in self.members]

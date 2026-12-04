"""确定性冲突检测：先把同一问题聚成簇，再按簇生成冲突组。

同一行不同问题不会被合并——簇的形成要求标题语义也相似。
"""
from __future__ import annotations

from services.change_review.conflict.matcher import (
    categories_differ,
    evidence_conflict,
    severity_gap,
    title_similarity,
    verdict_conflict,
)
from services.change_review.conflict.models import ConflictGroup, ConflictMember
from services.change_review.conflict.normalizer import intervals_overlap, normalize_location
from services.change_review.schemas import canonical_key

TITLE_SIMILARITY_THRESHOLD = 0.5


class _UnionFind:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, item: int) -> int:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: int, right: int) -> None:
        self.parent[self.find(left)] = self.find(right)


def _same_issue(a, b) -> bool:
    if canonical_key(a) == canonical_key(b):
        return True
    loc_a, loc_b = normalize_location(a), normalize_location(b)
    return (
        loc_a["file"] == loc_b["file"]
        and intervals_overlap(loc_a, loc_b)
        and title_similarity(a.title, b.title) >= TITLE_SIMILARITY_THRESHOLD
    )


def detect_conflicts(findings: list[tuple[str, object]]) -> list[ConflictGroup]:
    if len(findings) < 2:
        return []

    union = _UnionFind(len(findings))
    for i in range(len(findings)):
        for j in range(i + 1, len(findings)):
            if _same_issue(findings[i][1], findings[j][1]):
                union.union(i, j)

    clusters: dict[int, list[int]] = {}
    for index in range(len(findings)):
        clusters.setdefault(union.find(index), []).append(index)

    groups: list[ConflictGroup] = []
    for indexes in clusters.values():
        if len(indexes) < 2:
            continue
        members = [findings[index] for index in indexes]
        lead_id = members[0][0]
        member_rows = [
            ConflictMember(finding_id=member_id, role="lead" if index == 0 else "member")
            for index, (member_id, _) in enumerate(members)
        ]

        groups.append(
            ConflictGroup(
                conflict_type="DUPLICATE",
                members=list(member_rows),
                canonical_finding_id=lead_id,
            )
        )
        if any(categories_differ(members[0][1].category, item[1].category) for item in members[1:]):
            groups.append(
                ConflictGroup(
                    conflict_type="CATEGORY_CONFLICT",
                    members=[ConflictMember(finding_id=member_id, role="member") for member_id, _ in members],
                )
            )
        if any(severity_gap(members[0][1].severity, item[1].severity) >= 2 for item in members[1:]):
            groups.append(
                ConflictGroup(
                    conflict_type="SEVERITY_CONFLICT",
                    members=[ConflictMember(finding_id=member_id, role="disputed") for member_id, _ in members],
                )
            )
        if any(evidence_conflict(members[0][1], item[1]) for item in members[1:]):
            groups.append(
                ConflictGroup(
                    conflict_type="EVIDENCE_CONFLICT",
                    members=[ConflictMember(finding_id=member_id, role="member") for member_id, _ in members],
                )
            )
        if any(verdict_conflict(members[0][1], item[1]) for item in members[1:]):
            groups.append(
                ConflictGroup(
                    conflict_type="VERDICT_CONFLICT",
                    members=[ConflictMember(finding_id=member_id, role="disputed") for member_id, _ in members],
                )
            )
    return groups

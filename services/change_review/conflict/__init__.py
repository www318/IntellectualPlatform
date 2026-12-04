"""Finding 冲突检测与分组。

确定性算法优先：只有位置与语义都对得上的 Finding 才会被分组；同一行不同问题
不会被误合并。语义模型只产生候选，不在此处裁决。
"""
from services.change_review.conflict.detector import detect_conflicts
from services.change_review.conflict.models import (
    CONFLICT_TYPES,
    ConflictGroup,
    ConflictMember,
)

__all__ = ["CONFLICT_TYPES", "ConflictGroup", "ConflictMember", "detect_conflicts"]

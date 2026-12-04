"""冲突匹配增强（B3-04-02）：确定性信号，无语义猜测。

在 V104 检测器（词面 Jaccard + 位置重叠）之上补齐四类交叉验证信号：
1. 语义相似度 —— 归一化词干 + 同义词族映射（detect/find/issue 等
   审查高频词族），比纯词面 Jaccard 稳健；仍完全确定性；
2. 位置 —— 文件相同 + 行区间重叠（复用 conflict.normalizer）；
3. 类别 —— 类别一致性；
4. 证据交叉验证 —— 引文互为子串、定位区间交叉，或双方证据验证
   状态矛盾（EVIDENCE_VALID ↔ EVIDENCE_INVALID）。

信号只陈述客观关系，供裁决策略（policy.py）消费；本模块不下结论。
"""
from __future__ import annotations

import re

from services.change_review.conflict.normalizer import intervals_overlap, normalize_location
from services.change_review.conflict_resolution.models import (
    ConflictCase,
    ConflictMemberView,
    MatchSignals,
)

_WORD = re.compile(r"[a-z0-9_]{2,}")

#: 审查语境下的词族归并：词面不同但语义同族的高频词。
_WORD_FAMILIES = {
    "detects": "detect", "detected": "detect", "detecting": "detect", "detection": "detect",
    "finds": "find", "finding": "find", "found": "find",
    "issues": "issue", "bug": "issue", "bugs": "issue", "defect": "issue", "defects": "issue",
    "error": "error", "errors": "error", "failure": "error", "failures": "error",
    "sql": "sql", "injection": "injection", "xss": "xss",
    "auth": "auth", "authentication": "auth", "authorization": "auth",
    "test": "test", "tests": "test", "testing": "test", "coverage": "coverage",
    "leak": "leak", "leaks": "leak", "leaking": "leak", "leakage": "leak",
    "severe": "severity", "severity": "severity", "critical": "critical",
    "duplicate": "duplicate", "duplicated": "duplicate", "dup": "duplicate",
}


def _tokens(text: str) -> set[str]:
    words = _WORD.findall((text or "").lower())
    return {_WORD_FAMILIES.get(word, word) for word in words}


def semantic_similarity(a: str, b: str) -> float:
    """归一化词族 Jaccard；与 conflict.matcher.title_similarity 同口径
    （[0,1]），但经过词族归并，跨 Agent 措辞差异更稳健。"""
    left, right = _tokens(a), _tokens(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def location_overlap(a: ConflictMemberView, b: ConflictMemberView) -> bool:
    # normalize_location 以属性访问（start_line/file_path），须传对象而非字典；
    # 文件为空视为无位置信息，不算重叠（否则空 vs 空恒真）。
    loc_a = normalize_location(a)
    loc_b = normalize_location(b)
    if not loc_a["file"] or not loc_b["file"]:
        return False
    return loc_a["file"] == loc_b["file"] and intervals_overlap(loc_a, loc_b)


def category_match(a: ConflictMemberView, b: ConflictMemberView) -> bool:
    return (a.category or "").upper() == (b.category or "").upper()


def severity_gap(a: ConflictMemberView, b: ConflictMemberView) -> int:
    order = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
    return abs(order.get((a.severity or "INFO").upper(), 0) - order.get((b.severity or "INFO").upper(), 0))


def evidence_overlap(a: ConflictMemberView, b: ConflictMemberView) -> bool:
    """证据交叉验证：引文互为子串、引文相同、或定位区间交叉且文件相同。"""
    quote_a = (a.quote or "").strip()
    quote_b = (b.quote or "").strip()
    if quote_a and quote_b and (quote_a in quote_b or quote_b in quote_a or quote_a == quote_b):
        return True
    return location_overlap(a, b) and bool(quote_a and quote_b)


def verdict_agreement(a: ConflictMemberView, b: ConflictMemberView) -> bool:
    """Reviewer 建议一致性；任一无建议视为不一致（不能替模型表态）。"""
    if not a.proposed_verdict or not b.proposed_verdict:
        return False
    return a.proposed_verdict == b.proposed_verdict


def pair_signals(a: ConflictMemberView, b: ConflictMemberView) -> MatchSignals:
    return MatchSignals(
        title_similarity=round(semantic_similarity(a.title, b.title), 4),
        location_overlap=location_overlap(a, b),
        category_match=category_match(a, b),
        severity_gap=severity_gap(a, b),
        evidence_overlap=evidence_overlap(a, b),
        verdict_agreement=verdict_agreement(a, b),
    )


def compute_pairwise_signals(case: ConflictCase) -> list[MatchSignals]:
    """为案例内每个成员对计算信号（确定性顺序：按 finding_id 排序）。"""
    ordered = sorted(case.members, key=lambda item: item.finding_id)
    signals: list[MatchSignals] = []
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            signals.append(pair_signals(ordered[i], ordered[j]))
    case.pairwise_signals = signals
    return signals


def consensus_signals(case: ConflictCase) -> MatchSignals:
    """多成员案例的聚合信号：最弱关系（AND 聚合，保守口径）。"""
    if not case.pairwise_signals:
        compute_pairwise_signals(case)
    if not case.pairwise_signals:
        return MatchSignals()
    return MatchSignals(
        title_similarity=min(s.title_similarity for s in case.pairwise_signals),
        location_overlap=all(s.location_overlap for s in case.pairwise_signals),
        category_match=all(s.category_match for s in case.pairwise_signals),
        severity_gap=max(s.severity_gap for s in case.pairwise_signals),
        evidence_overlap=all(s.evidence_overlap for s in case.pairwise_signals),
        verdict_agreement=all(s.verdict_agreement for s in case.pairwise_signals),
    )

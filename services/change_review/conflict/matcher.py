"""确定性相似度与冲突特征判定。"""
from __future__ import annotations

import re

_WORD = re.compile(r"[a-z0-9_]{3,}")


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall((text or "").lower()))


def title_similarity(a: str, b: str) -> float:
    left, right = _tokens(a), _tokens(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def categories_differ(a: str, b: str) -> bool:
    return (a or "").upper() != (b or "").upper()


def severity_gap(a: str, b: str) -> int:
    order = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
    return abs(order.get((a or "INFO").upper(), 0) - order.get((b or "INFO").upper(), 0))


def evidence_conflict(a, b) -> bool:
    quote_a = (getattr(a, "quote", "") or "").strip()
    quote_b = (getattr(b, "quote", "") or "").strip()
    return bool(quote_a) and bool(quote_b) and quote_a != quote_b


def verdict_conflict(a, b) -> bool:
    status_a = (getattr(a, "verification_status", "") or "").upper()
    status_b = (getattr(b, "verification_status", "") or "").upper()
    return {status_a, status_b} == {"EVIDENCE_VALID", "EVIDENCE_INVALID"}

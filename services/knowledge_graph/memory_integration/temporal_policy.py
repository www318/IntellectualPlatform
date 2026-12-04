"""KG-13-04 时间策略：统一区间语义与状态判定。

Memory 与 Graph 必须使用同一套边界定义：

* Valid Time：``valid_from <= t < valid_to``（``valid_to`` 为空表示仍然有效）
* Transaction Time：``tx_from <= t < tx_to``（``tx_to`` 为空表示系统仍然相信）

被撤销（retracted / deleted）的内容不作为有效事实返回。
"""
from __future__ import annotations

from datetime import UTC, datetime

INVALID_STATUSES = {"retracted", "deleted"}


def ensure_aware(value: datetime | None, field: str) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if not isinstance(value, datetime):
        raise ValueError(f"{field} must be a datetime")
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def valid_contains(valid_from, valid_to, at: datetime) -> bool:
    if valid_from is not None and at < valid_from:
        return False
    return valid_to is None or at < valid_to


def tx_contains(tx_from, tx_to, at: datetime) -> bool:
    if tx_from is not None and at < tx_from:
        return False
    return tx_to is None or at < tx_to


def is_effective(status: str) -> bool:
    """retracted / deleted 不作为有效事实。"""
    return str(status or "").strip().lower() not in INVALID_STATUSES


def interval_semantics() -> str:
    return "[from, to)"

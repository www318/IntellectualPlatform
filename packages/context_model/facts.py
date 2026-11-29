"""IPX Context 的双时态事实模型（文档 §5.3）。

每条事实有两个时间轴，缺一不可：

* ``valid_from`` / ``valid_to``：事实在现实世界中生效的区间；
* ``recorded_from`` / ``recorded_to``：IPX 在什么时刻相信它。

「张三 2025 年起负责采购」这条事实可能直到 2026 年才被录入。只保留现实时间
就无法回答「上个月系统是怎么判断的」，只保留记录时间则无法处理追溯生效。

新事实不会覆盖旧事实：旧记录被关闭（``recorded_to`` 收口、状态转
SUPERSEDED），历史查询仍然可回放。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Iterable

FACT_STATUSES = frozenset({"ACTIVE", "SUPERSEDED", "RETRACTED", "DISPUTED"})

Window = tuple[datetime | None, datetime | None]


def utcnow() -> datetime:
    return datetime.now(UTC)


def _overlaps(left: Window, right: Window) -> bool:
    """半开区间相交判断，``None`` 视为无穷远。"""
    left_from, left_to = left
    right_from, right_to = right
    if left_to is not None and right_from is not None and left_to <= right_from:
        return False
    if right_to is not None and left_from is not None and left_from >= right_to:
        return False
    return True


@dataclass(frozen=True, slots=True)
class Fact:
    tenant_id: str
    subject: str
    predicate: str
    object: str
    valid_from: datetime
    fact_id: str = ""
    valid_to: datetime | None = None
    recorded_from: datetime = None  # type: ignore[assignment]
    recorded_to: datetime | None = None
    confidence: float = 1.0
    evidence_ids: tuple[str, ...] = ()
    source_version: str = ""
    status: str = "ACTIVE"

    def __post_init__(self) -> None:
        if not self.fact_id:
            object.__setattr__(self, "fact_id", uuid.uuid4().hex)
        if self.recorded_from is None:
            object.__setattr__(self, "recorded_from", utcnow())
        for name in ("tenant_id", "subject", "predicate", "object"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"fact requires a non-empty {name}")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be within 0..1")
        if self.status not in FACT_STATUSES:
            raise ValueError(f"unsupported fact status: {self.status}")
        for name in ("valid_from", "recorded_from"):
            if getattr(self, name).tzinfo is None:
                raise ValueError(f"{name} must be timezone-aware")
        if self.valid_to is not None and self.valid_to <= self.valid_from:
            raise ValueError("valid_to must be after valid_from")
        if self.recorded_to is not None and self.recorded_to <= self.recorded_from:
            raise ValueError("recorded_to must be after recorded_from")

    @property
    def valid_window(self) -> Window:
        return (self.valid_from, self.valid_to)

    @property
    def current(self) -> bool:
        return self.recorded_to is None

    def valid_at(self, moment: datetime) -> bool:
        return self.valid_from <= moment and (self.valid_to is None or moment < self.valid_to)

    def known_at(self, moment: datetime) -> bool:
        return self.recorded_from <= moment and (self.recorded_to is None or moment < self.recorded_to)

    def to_dict(self) -> dict:
        return {
            "fact_id": self.fact_id,
            "tenant_id": self.tenant_id,
            "subject": self.subject,
            "predicate": self.predicate,
            "object": self.object,
            "valid_from": self.valid_from.isoformat(),
            "valid_to": self.valid_to.isoformat() if self.valid_to else None,
            "recorded_from": self.recorded_from.isoformat(),
            "recorded_to": self.recorded_to.isoformat() if self.recorded_to else None,
            "confidence": self.confidence,
            "evidence_ids": list(self.evidence_ids),
            "source_version": self.source_version,
            "status": self.status,
        }


class TemporalFactStore:
    """内存版双时态事实库，语义即 PostgreSQL + 图投影的写入规则。"""

    def __init__(self, *, require_evidence: bool = True) -> None:
        self.require_evidence = require_evidence
        self._facts: dict[tuple[str, str, str], list[Fact]] = {}
        self._index: dict[str, Fact] = {}

    def assert_fact(self, fact: Fact, *, now: datetime | None = None, supersede: bool = True) -> Fact:
        """写入一条事实，并关闭与它冲突的在信记录。"""
        if fact.fact_id in self._index:
            return self._index[fact.fact_id]
        if self.require_evidence and fact.status == "ACTIVE" and not fact.evidence_ids:
            raise ValueError("a fact asserted as ACTIVE requires evidence_ids")
        moment = now or utcnow()
        key = (fact.tenant_id, fact.subject, fact.predicate)
        history = self._facts.setdefault(key, [])

        for previous in list(history):
            if previous.object == fact.object and previous.current and previous.valid_window == fact.valid_window:
                return previous
            if supersede and previous.current and previous.object != fact.object and _overlaps(
                previous.valid_window, fact.valid_window
            ):
                # 新事实从更晚的时刻开始生效，说明旧事实在那一刻结束：
                # 记录区间关闭的同时，现实区间也收口到新事实的起点。
                valid_to = previous.valid_to
                if valid_to is None and fact.valid_from > previous.valid_from:
                    valid_to = fact.valid_from
                closed = replace(previous, valid_to=valid_to, recorded_to=moment, status="SUPERSEDED")
                self._replace(history, previous, closed)

        history.append(fact)
        self._index[fact.fact_id] = fact
        return fact

    def retract(self, fact_id: str, *, now: datetime | None = None) -> Fact:
        """撤回事实：现实时间不变，只关闭记录区间，历史查询仍然看得到。"""
        fact = self._index.get(fact_id)
        if fact is None:
            raise KeyError(f"unknown fact: {fact_id}")
        if not fact.current:
            return fact
        closed = replace(fact, recorded_to=now or utcnow(), status="RETRACTED")
        self._replace(self._facts[(fact.tenant_id, fact.subject, fact.predicate)], fact, closed)
        return closed

    def valid_at(self, *, tenant_id: str, when: datetime, subject: str | None = None,
                 predicate: str | None = None) -> list[Fact]:
        """现实时间在 ``when`` 有效的事实，包括已被后续事实接替的历史。"""
        return self._select(tenant_id, subject, predicate, lambda fact: fact.valid_at(when))

    def known_at(self, *, tenant_id: str, recorded_at: datetime, subject: str | None = None,
                 predicate: str | None = None) -> list[Fact]:
        """``recorded_at`` 时刻系统的认知快照，用于回放当时的判断。"""
        return self._select(tenant_id, subject, predicate, lambda fact: fact.known_at(recorded_at))

    def history(self, *, tenant_id: str, subject: str, predicate: str) -> list[Fact]:
        facts = self._facts.get((tenant_id, subject, predicate), [])
        return sorted(facts, key=lambda fact: (fact.recorded_from, fact.fact_id))

    def conflicts(self, *, tenant_id: str | None = None) -> list[tuple[Fact, Fact]]:
        """仍然生效但现实区间重叠的不同取值——需要业务侧裁决。"""
        pairs: list[tuple[Fact, Fact]] = []
        for (fact_tenant, _, _), history in self._facts.items():
            if tenant_id is not None and fact_tenant != tenant_id:
                continue
            active = [fact for fact in history if fact.current and fact.status == "ACTIVE"]
            for index, left in enumerate(active):
                for right in active[index + 1:]:
                    if left.object != right.object and _overlaps(left.valid_window, right.valid_window):
                        pairs.append((left, right))
        return pairs

    def _select(self, tenant_id: str, subject: str | None, predicate: str | None,
                predicate_fn) -> list[Fact]:
        selected: list[Fact] = []
        for (fact_tenant, fact_subject, fact_predicate), history in self._facts.items():
            if fact_tenant != tenant_id:
                continue
            if subject is not None and fact_subject != subject:
                continue
            if predicate is not None and fact_predicate != predicate:
                continue
            selected.extend(fact for fact in history if predicate_fn(fact))
        return sorted(selected, key=lambda fact: (fact.valid_from, fact.fact_id))

    def _replace(self, history: list[Fact], old: Fact, new: Fact) -> None:
        for index, fact in enumerate(history):
            if fact.fact_id == old.fact_id:
                history[index] = new
                self._index[new.fact_id] = new
                return
        raise KeyError(old.fact_id)

"""IPX Context 服务（文档 §5.1）。

流程：Episode 摄入 → 实体解析 → 事实构建 → 双时态写入 → 上下文检索。

服务层只依赖 ``packages.context_model``（时间语义）与 ``packages.fact_extraction``
（确定性抽取），不直接碰数据库：存储是可替换的端口，PostgreSQL + 图投影由
基础设施层实现。这样时间语义只有一处定义，不会在 SQL 里再写一遍。
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Iterable, Mapping

from packages.fact_extraction.extractor import extract_facts
from packages.context_model import Fact, TemporalFactStore
from packages.event_core import EventEnvelope

EPISODE_SOURCES = frozenset({"conversation", "document", "business_event", "agent_run"})

_COMPANY_SUFFIXES = ("有限责任公司", "股份有限公司", "有限公司", "集团", "公司")
_SPACE = re.compile(r"[\s\u3000]+")


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Episode:
    """一次可回放的输入：对话、文档片段、业务事件或 Agent 运行记录。"""

    tenant_id: str
    source: str
    source_id: str
    text: str
    occurred_at: datetime
    episode_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.source not in EPISODE_SOURCES:
            raise ValueError(f"unsupported episode source: {self.source}")
        if not self.tenant_id or not self.source_id:
            raise ValueError("episode requires tenant_id and source_id")
        if not self.text.strip():
            raise ValueError("episode text must not be empty")
        if self.occurred_at.tzinfo is None:
            raise ValueError("occurred_at must be timezone-aware")


@dataclass(frozen=True, slots=True)
class Entity:
    entity_id: str
    tenant_id: str
    name: str
    kind: str = "organization"
    aliases: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ContextBundle:
    """交给 Agent 的上下文：事实 + 证据 + 时间锚点。"""

    subject: str
    facts: tuple[Fact, ...]
    episodes: tuple[Episode, ...]
    as_of: datetime
    generated_at: datetime

    @property
    def evidence_ids(self) -> tuple[str, ...]:
        seen: list[str] = []
        for fact in self.facts:
            for evidence in fact.evidence_ids:
                if evidence not in seen:
                    seen.append(evidence)
        return tuple(seen)

    def to_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "as_of": self.as_of.isoformat(),
            "generated_at": self.generated_at.isoformat(),
            "facts": [fact.to_dict() for fact in self.facts],
            "episodes": [{"episode_id": e.episode_id, "source": e.source, "source_id": e.source_id}
                         for e in self.episodes],
            "evidence_ids": list(self.evidence_ids),
        }


class EntityResolver:
    """确定性的实体消歧：归一化名称 + 后缀剥离 + 别名合并。

    不调用模型是刻意的：实体 ID 一旦把两个供应商合并，历史风险查询就会串账，
    所以自动合并只做可解释的形态归一，真正的消歧仍需人工确认。
    """

    def __init__(self) -> None:
        self._by_key: dict[tuple[str, str], Entity] = {}
        self._by_id: dict[str, Entity] = {}
        self._redirect: dict[str, str] = {}

    def normalize(self, name: str) -> str:
        collapsed = _SPACE.sub("", name.strip())
        for suffix in _COMPANY_SUFFIXES:
            if collapsed.endswith(suffix) and len(collapsed) > len(suffix):
                collapsed = collapsed[: -len(suffix)]
                break
        return collapsed.casefold()

    def resolve(self, name: str, tenant_id: str, *, kind: str = "organization") -> Entity:
        if not name.strip():
            raise ValueError("entity name must not be empty")
        key = (tenant_id, self.normalize(name))
        existing = self._by_key.get(key)
        if existing is not None:
            return self._resolve_redirect(existing)
        entity = Entity(entity_id=uuid.uuid4().hex, tenant_id=tenant_id, name=name.strip(),
                        kind=kind, aliases=frozenset({name.strip()}))
        self._by_key[key] = entity
        self._by_id[entity.entity_id] = entity
        return entity

    def merge(self, keep_id: str, drop_id: str) -> Entity:
        keep, drop = self._by_id.get(keep_id), self._by_id.get(drop_id)
        if keep is None or drop is None:
            raise KeyError("both entities must exist before merging")
        if keep.tenant_id != drop.tenant_id:
            raise ValueError("cannot merge entities across tenants")
        merged = Entity(
            entity_id=keep.entity_id,
            tenant_id=keep.tenant_id,
            name=keep.name,
            kind=keep.kind,
            aliases=keep.aliases | drop.aliases,
        )
        self._by_id[keep.entity_id] = merged
        self._by_key[(keep.tenant_id, self.normalize(keep.name))] = merged
        self._redirect[drop.entity_id] = keep.entity_id
        return merged

    def get(self, entity_id: str) -> Entity:
        return self._resolve_redirect(self._by_id[self._redirect.get(entity_id, entity_id)])

    def _resolve_redirect(self, entity: Entity) -> Entity:
        seen = 0
        while entity.entity_id in self._redirect and seen < 8:
            entity = self._by_id[self._redirect[entity.entity_id]]
            seen += 1
        return entity


class ContextEngine:
    """长期记忆与上下文的写入/读取入口。"""

    def __init__(self, *, store: TemporalFactStore | None = None, resolver: EntityResolver | None = None,
                 outbox: Any = None) -> None:
        self.store = store or TemporalFactStore()
        self.resolver = resolver or EntityResolver()
        self.outbox = outbox
        self._episodes: dict[str, Episode] = {}

    def ingest(self, episode: Episode, *, now: datetime | None = None) -> list[Fact]:
        """把一段输入变成事实。没有抽到事实时也保留 Episode，供后续重放。"""
        self._episodes[episode.episode_id] = episode
        recorded_at = now or utcnow()
        facts: list[Fact] = []
        for candidate in extract_facts(episode.text, default_from=episode.occurred_at):
            subject = self.resolver.resolve(candidate.subject, episode.tenant_id)
            fact = Fact(
                tenant_id=episode.tenant_id,
                subject=subject.name,
                predicate=candidate.predicate,
                object=candidate.object,
                valid_from=candidate.valid_from,
                valid_to=candidate.valid_to,
                recorded_from=recorded_at,
                confidence=candidate.confidence,
                evidence_ids=(episode.episode_id,),
                source_version=episode.source_id,
            )
            stored = self.store.assert_fact(fact, now=recorded_at)
            facts.append(stored)
            self._publish(stored)
        return facts

    def remember(self, fact: Fact, *, now: datetime | None = None) -> Fact:
        """直接写入已构建的事实（例如来自业务事件或人工确认）。"""
        stored = self.store.assert_fact(fact, now=now or utcnow())
        self._publish(stored)
        return stored

    def context_for(self, *, tenant_id: str, subject: str, as_of: datetime | None = None,
                    limit: int = 20) -> ContextBundle:
        moment = as_of or utcnow()
        facts = self.store.valid_at(tenant_id=tenant_id, when=moment, subject=subject)[:limit]
        episodes: list[Episode] = []
        for fact in facts:
            for evidence in fact.evidence_ids:
                episode = self._episodes.get(evidence)
                if episode is not None and episode not in episodes:
                    episodes.append(episode)
        return ContextBundle(subject=subject, facts=tuple(facts), episodes=tuple(episodes),
                             as_of=moment, generated_at=utcnow())

    def provenance(self, fact_id: str) -> tuple[Episode, ...]:
        fact = next((item for history in self.store._facts.values() for item in history
                     if item.fact_id == fact_id), None)
        if fact is None:
            raise KeyError(f"unknown fact: {fact_id}")
        return tuple(self._episodes[evidence] for evidence in fact.evidence_ids
                     if evidence in self._episodes)

    def _publish(self, fact: Fact) -> None:
        if self.outbox is None:
            return
        self.outbox.add(EventEnvelope(
            event_type="context.fact.recorded",
            tenant_id=fact.tenant_id,
            source="context-engine",
            aggregate_id=fact.fact_id,
            aggregate_version=1,
            payload={"fact_id": fact.fact_id, "subject": fact.subject, "predicate": fact.predicate},
        ))

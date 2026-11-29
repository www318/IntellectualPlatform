from __future__ import annotations

from datetime import UTC, datetime

import pytest

from packages.event_core import Outbox
from services.context_engine import ContextEngine, EntityResolver, Episode

OCCURRED = datetime(2026, 1, 1, tzinfo=UTC)


def episode(text: str = "自2025年1月起，张三负责采购。", **overrides) -> Episode:
    values = dict(tenant_id="tenant-1", source="document", source_id="doc-1",
                  text=text, occurred_at=OCCURRED)
    values.update(overrides)
    return Episode(**values)


def test_ingest_turns_text_into_bi_temporal_facts():
    engine = ContextEngine()
    source = episode()
    facts = engine.ingest(source)

    assert len(facts) == 1
    fact = facts[0]
    assert fact.subject == "张三"
    assert fact.predicate == "RESPONSIBLE_FOR"
    assert fact.object == "采购"
    assert fact.valid_from == datetime(2025, 1, 1, tzinfo=UTC)
    assert fact.evidence_ids == (source.episode_id,)
    assert engine.provenance(fact.fact_id) == (source,)


def test_context_bundle_carries_evidence_and_respects_as_of():
    engine = ContextEngine()
    engine.ingest(episode())

    bundle = engine.context_for(tenant_id="tenant-1", subject="张三",
                                as_of=datetime(2025, 6, 1, tzinfo=UTC))
    assert [fact.object for fact in bundle.facts] == ["采购"]
    assert len(bundle.episodes) == 1
    assert bundle.evidence_ids == (bundle.episodes[0].episode_id,)

    before = engine.context_for(tenant_id="tenant-1", subject="张三",
                                as_of=datetime(2024, 1, 1, tzinfo=UTC))
    assert before.facts == ()


def test_entity_resolver_normalizes_suffixes_and_merges_aliases():
    resolver = EntityResolver()
    full = resolver.resolve("字节跳动有限公司", "tenant-1")
    short = resolver.resolve("字节跳动", "tenant-1")
    assert full.entity_id == short.entity_id

    other = resolver.resolve("字节跳动（上海）有限公司", "tenant-1")
    merged = resolver.merge(full.entity_id, other.entity_id)
    assert other.name in merged.aliases and full.name in merged.aliases
    assert resolver.get(other.entity_id).entity_id == full.entity_id

    with pytest.raises(ValueError, match="across tenants"):
        resolver.merge(full.entity_id, resolver.resolve("另一家公司", "tenant-2").entity_id)


def test_ingest_publishes_context_events_through_the_outbox():
    outbox = Outbox()
    engine = ContextEngine(outbox=outbox)
    engine.ingest(episode())

    pending = outbox.uncommitted()
    assert len(pending) == 1
    assert pending[0].event_type == "context.fact.recorded"
    assert pending[0].topic == "ipx.context.events"
    assert pending[0].payload["subject"] == "张三"


def test_episode_validation():
    with pytest.raises(ValueError, match="source"):
        episode(source="email")
    with pytest.raises(ValueError, match="text"):
        episode(text="   ")
    with pytest.raises(ValueError, match="timezone-aware"):
        episode(occurred_at=datetime(2026, 1, 1))

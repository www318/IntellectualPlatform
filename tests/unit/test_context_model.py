from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.context_model import Fact, TemporalFactStore

T0 = datetime(2025, 1, 1, tzinfo=UTC)
T1 = datetime(2026, 1, 1, tzinfo=UTC)
T2 = datetime(2026, 6, 1, tzinfo=UTC)


def fact(**overrides) -> Fact:
    values = dict(
        tenant_id="tenant-1",
        subject="张三",
        predicate="RESPONSIBLE_FOR",
        object="采购",
        valid_from=T0,
        recorded_from=T0,
        evidence_ids=("ev-1",),
    )
    values.update(overrides)
    return Fact(**values)


def test_asserting_a_new_value_supersedes_but_keeps_history():
    store = TemporalFactStore()
    old = store.assert_fact(fact(), now=T0)
    new = store.assert_fact(fact(object="供应链", valid_from=T2, recorded_from=T2, evidence_ids=("ev-2",)), now=T2)

    history = store.history(tenant_id="tenant-1", subject="张三", predicate="RESPONSIBLE_FOR")
    assert [item.object for item in history] == ["采购", "供应链"]
    superseded = next(item for item in history if item.fact_id == old.fact_id)
    assert superseded.status == "SUPERSEDED"
    assert superseded.recorded_to == T2
    assert new.status == "ACTIVE" and new.recorded_to is None


def test_real_world_time_and_system_time_are_independent():
    store = TemporalFactStore()
    store.assert_fact(fact(), now=T0)
    store.assert_fact(fact(object="供应链", valid_from=T2, recorded_from=T2, evidence_ids=("ev-2",)), now=T2)

    assert [item.object for item in store.valid_at(tenant_id="tenant-1", when=T1)] == ["采购"]
    assert [item.object for item in store.valid_at(tenant_id="tenant-1", when=T2 + timedelta(days=1))] == ["供应链"]

    assert [item.object for item in store.known_at(tenant_id="tenant-1", recorded_at=T1)] == ["采购"]
    assert [item.object for item in store.known_at(tenant_id="tenant-1", recorded_at=T2 + timedelta(days=1))] == [
        "供应链",
    ]


def test_retraction_closes_the_record_without_rewriting_validity():
    store = TemporalFactStore()
    original = store.assert_fact(fact(), now=T0)
    retracted = store.retract(original.fact_id, now=T2)

    assert retracted.status == "RETRACTED"
    assert retracted.valid_from == original.valid_from
    assert store.known_at(tenant_id="tenant-1", recorded_at=T2 + timedelta(hours=1)) == []
    assert [item.object for item in store.valid_at(tenant_id="tenant-1", when=T1)] == ["采购"]


def test_conflicts_are_visible_when_supersede_is_disabled():
    store = TemporalFactStore()
    store.assert_fact(fact(object="采购"), now=T0)
    store.assert_fact(fact(object="供应链", evidence_ids=("ev-2",)), now=T1, supersede=False)

    conflicts = store.conflicts(tenant_id="tenant-1")
    assert len(conflicts) == 1
    objects = {conflicts[0][0].object, conflicts[0][1].object}
    assert objects == {"采购", "供应链"}


def test_active_facts_require_evidence_and_valid_confidence():
    store = TemporalFactStore()
    with pytest.raises(ValueError, match="evidence_ids"):
        store.assert_fact(fact(evidence_ids=()))
    with pytest.raises(ValueError, match="confidence"):
        fact(confidence=1.5)
    with pytest.raises(ValueError, match="valid_to"):
        fact(valid_from=T2, valid_to=T1)
    with pytest.raises(ValueError, match="timezone-aware"):
        fact(valid_from=datetime(2026, 1, 1))


def test_reasserting_the_same_fact_is_idempotent():
    store = TemporalFactStore()
    first = store.assert_fact(fact(), now=T0)
    second = store.assert_fact(fact(), now=T1)
    assert second.fact_id == first.fact_id
    assert len(store.history(tenant_id="tenant-1", subject="张三", predicate="RESPONSIBLE_FOR")) == 1

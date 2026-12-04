from __future__ import annotations

from datetime import UTC, datetime

import pytest

from packages.context_model import (
    Entity,
    EntityAlias,
    Evidence,
    Ontology,
    Relationship,
    normalize_name,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
T1 = datetime(2026, 6, 1, tzinfo=UTC)


def entity(**overrides) -> Entity:
    values = dict(tenant_id="tenant-1", entity_type="PERSON", canonical_name="张三")
    values.update(overrides)
    return Entity(**values)


def relationship(**overrides) -> Relationship:
    values = dict(
        tenant_id="tenant-1",
        subject_entity_id="entity-a",
        predicate="RESPONSIBLE_FOR",
        object_entity_id="entity-b",
        tx_from=T0,
    )
    values.update(overrides)
    return Relationship(**values)


def test_normalize_name_folds_width_case_and_separators():
    assert normalize_name("  Zhang  San ") == "zhangsan"
    assert normalize_name("ＩＰＸ　平台") == "ipx平台"
    assert normalize_name("Relations-Of_Use") == "relationsofuse"


def test_entity_generates_stable_id_and_rejects_unknown_status():
    first = entity()
    assert first.entity_id
    assert first.to_dict()["id"] == first.entity_id
    with pytest.raises(ValueError):
        entity(status="UNKNOWN")
    with pytest.raises(ValueError):
        entity(canonical_name="   ")


def test_merged_entity_requires_target_and_cannot_merge_into_itself():
    with pytest.raises(ValueError):
        entity(status="MERGED")
    with pytest.raises(ValueError):
        entity(entity_id="entity-1", status="MERGED", merged_into_id="entity-1")
    merged = entity(entity_id="entity-1", status="MERGED", merged_into_id="entity-2")
    assert merged.to_dict()["merged_into_id"] == "entity-2"


def test_alias_normalizes_surface_form_and_validates_status():
    alias = EntityAlias(tenant_id="tenant-1", entity_id="entity-1", alias="Zhang  San")
    assert alias.normalized_alias == "zhangsan"
    assert alias.status == "APPROVED"
    with pytest.raises(ValueError):
        EntityAlias(tenant_id="tenant-1", entity_id="entity-1", alias="  ")
    with pytest.raises(ValueError):
        EntityAlias(tenant_id="tenant-1", entity_id="entity-1", alias="x", status="PENDING")


def test_relationship_rejects_self_loop_and_invalid_windows():
    with pytest.raises(ValueError):
        relationship(object_entity_id="entity-a")
    with pytest.raises(ValueError):
        relationship(valid_from=T1, valid_to=T0)
    with pytest.raises(ValueError):
        relationship(tx_from=T1, tx_to=T0)


def test_relationship_exposes_both_timelines():
    payload = relationship(valid_from=T0, valid_to=T1).to_dict()
    assert payload["valid_from"] == T0.isoformat()
    assert payload["valid_to"] == T1.isoformat()
    assert payload["tx_from"] == T0.isoformat()
    assert payload["tx_to"] is None


def test_evidence_hashes_excerpt_and_checks_pages():
    evidence = Evidence(
        tenant_id="tenant-1",
        relation_id="relation-1",
        document_id="document-1",
        excerpt="张三负责 IPX 后端",
        page_start=2,
        page_end=2,
    )
    assert len(evidence.excerpt_hash) == 64
    assert evidence.to_dict()["excerpt"] == "张三负责 IPX 后端"
    with pytest.raises(ValueError):
        Evidence(
            tenant_id="tenant-1",
            relation_id="relation-1",
            document_id="document-1",
            page_start=3,
            page_end=1,
        )


def test_ontology_is_versioned_and_requires_mapping_schema():
    ontology = Ontology(tenant_id="tenant-1", name="ipx-core", version=2, schema={"entity_types": ["PERSON"]})
    assert ontology.to_dict()["version"] == 2
    with pytest.raises(ValueError):
        Ontology(tenant_id="tenant-1", name="ipx-core", version=0)
    with pytest.raises(ValueError):
        Ontology(tenant_id="tenant-1", name="ipx-core", version=1, schema=[])

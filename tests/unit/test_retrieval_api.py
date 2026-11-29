from __future__ import annotations

import pytest

from packages.policy_core import PolicyEngine, Principal
from services.retrieval_api import Candidate, HybridRetrievalService, reciprocal_rank_fusion


def candidate(chunk_id: str, *, text: str = "条款正文", **overrides) -> Candidate:
    values = dict(chunk_id=chunk_id, document_id="doc-1", tenant_id="tenant-1", text=text,
                  source_uri="rustfs://contracts/a.pdf", page_from=3, page_to=3,
                  acl_subjects=frozenset({"user-1"}), version=2)
    values.update(overrides)
    return Candidate(**values)


def user(**overrides) -> Principal:
    values = dict(id="user-1", kind="user", tenant_id="tenant-1")
    values.update(overrides)
    return Principal(**values)


def test_rrf_fuses_by_rank_and_dedupes():
    fused = reciprocal_rank_fusion(
        [candidate("a"), candidate("b")],
        [candidate("c"), candidate("a")],
        k=60,
    )
    assert [item.chunk_id for item in fused] == ["a", "c", "b"]
    assert fused[0].score == pytest.approx(1 / 61 + 1 / 62, rel=1e-4)
    assert fused[0].score > fused[1].score > fused[2].score


def test_retrieval_drops_unauthorized_and_stale_candidates():
    service = HybridRetrievalService(PolicyEngine())
    dense = [
        candidate("c1"),
        candidate("c2", acl_subjects=frozenset({"group:legal"})),
        candidate("c3", acl_public=True, document_id="doc-2", version=1),
        candidate("c4", tenant_id="tenant-2"),
        candidate("c5", version=1),
    ]
    sparse = [candidate("c6", acl_subjects=frozenset({"user-9"}))]

    result = service.retrieve(
        user=user(attributes={"groups": ["legal"]}),
        dense=dense,
        sparse=sparse,
        active_versions={"doc-1": 2, "doc-2": 1},
    )

    assert [item.citation.chunk_id for item in result.evidence] == ["c1", "c2", "c3"]
    assert result.dropped_unauthorized == 2
    assert result.dropped_stale_version == 1


def test_evidence_is_budgeted_and_cited():
    service = HybridRetrievalService(PolicyEngine(), max_evidence=2, max_chars=120)
    dense = [candidate("c1", text="甲" * 100), candidate("c2", text="乙" * 100),
             candidate("c3", text="丙" * 100)]

    result = service.retrieve(user=user(), dense=dense, sparse=[])
    assert len(result.evidence) == 2
    assert sum(len(item.text) for item in result.evidence) <= 120
    assert result.citations[0].marker == 1
    assert result.citations[0].label() == "[1] rustfs://contracts/a.pdf p.3"
    assert result.context_text.startswith("[1]")


def test_empty_result_is_reported_honestly():
    service = HybridRetrievalService(PolicyEngine())
    result = service.retrieve(user=user(), dense=[], sparse=[candidate("x", tenant_id="t-other")],
                              active_versions={"doc-1": 2})
    assert not result.found
    assert result.citations == ()
    assert result.dropped_unauthorized == 1


def test_pipeline_arguments_are_validated():
    with pytest.raises(ValueError, match="max_evidence"):
        HybridRetrievalService(PolicyEngine(), max_evidence=0)
    with pytest.raises(ValueError, match="k must be"):
        reciprocal_rank_fusion([], k=0)
    with pytest.raises(ValueError, match="weights"):
        reciprocal_rank_fusion([], [], weights=[1.0])
    with pytest.raises(ValueError, match="version"):
        Candidate(chunk_id="c", document_id="d", tenant_id="t", text="x", version=0)

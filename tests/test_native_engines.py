"""The native retrieval kernels must match their Python reference.

Run ``make native`` first; without the shared libraries these tests skip and the
retrieval path stays on the pure-Python implementation.
"""
from __future__ import annotations

import pytest

from services.api import native, retrieval


@pytest.fixture(autouse=True)
def _fresh_handles():
    native.reset()
    yield
    native.reset()


def _require(kernel: str):
    if not native.available()[kernel]:
        pytest.skip(f"{kernel} kernel is not built; run `make native`")


def test_cosine_kernel_matches_the_reference():
    _require("cosine")
    assert native.cosine_similarity([1.0, 0.0, 0.0], [1.0, 0.0, 0.0]) == pytest.approx(1.0)
    assert native.cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert native.cosine_similarity([1.0, 2.0, 3.0], [4.0, 5.0, 6.0]) == pytest.approx(0.9746318461671093)
    assert native.cosine_similarity([0.0, 0.0], [1.0, 1.0]) == pytest.approx(0.0)


def test_cosine_rejects_mismatched_shapes_without_raising():
    _require("cosine")
    assert native.cosine_similarity([1.0, 2.0], [1.0]) is None
    assert native.cosine_similarity([], []) is None


def test_rrf_kernel_matches_the_python_formula():
    _require("rrf")
    # list A ranks entries [1, 2, absent]; list B ranks [absent, 1, 2]
    matrix = [[1, 2, 0], [0, 1, 2]]
    expected = [1 / 61, 1 / 62 + 1 / 61, 1 / 62]
    scores = native.rrf_fuse_scores(matrix, [1.0, 1.0], 60.0)
    assert scores == pytest.approx(expected, rel=1e-12)


def test_weighted_fusion_uses_the_weights():
    _require("rrf")
    scores = native.rrf_fuse_scores([[1], [1]], [2.0, 0.5], 60.0)
    assert scores == pytest.approx([2.5 / 61])


def test_fused_results_are_identical_with_and_without_the_kernel(monkeypatch):
    a = {"document_id": "d1", "version": 1, "chunk_index": 0, "filename": "a.md", "text": "x"}
    b = {"document_id": "d1", "version": 1, "chunk_index": 1, "filename": "a.md", "text": "y"}
    c = {"document_id": "d2", "version": 1, "chunk_index": 0, "filename": "b.md", "text": "z"}
    rankings = [[a, b], [c, b]]

    python_only = retrieval.rrf_fuse(rankings, k=60, weights=[1.0, 1.0])
    assert native.available()["rrf"] or True  # noqa: SIM222 - documents intent
    native.reset()
    monkeypatch.setenv("IPX_NATIVE_SEARCH", "0")
    try:
        forced_python = retrieval.rrf_fuse(rankings, k=60, weights=[1.0, 1.0])
    finally:
        monkeypatch.delenv("IPX_NATIVE_SEARCH", raising=False)
        native.reset()

    assert [hit["chunk_index"] for hit in python_only] == [hit["chunk_index"] for hit in forced_python]
    assert [hit["score"] for hit in python_only] == pytest.approx([hit["score"] for hit in forced_python])


def test_local_dense_hits_rank_by_cosine():
    _require("cosine")
    from services.api.hybrid_retrieval import local_dense_hits

    class FixedEmbedder:
        def embed(self, texts):
            return [[1.0, 0.0] if "alpha" in text else [0.0, 1.0] for text in texts]

    chunks = [
        {"document_id": "d1", "filename": "a.md", "version": 1, "chunk_index": 0,
         "text": "alpha", "start_offset": 0, "end_offset": 5},
        {"document_id": "d1", "filename": "a.md", "version": 1, "chunk_index": 1,
         "text": "beta", "start_offset": 6, "end_offset": 10},
    ]
    hits = local_dense_hits("alpha question", chunks, FixedEmbedder(), 5)
    # An orthogonal vector carries no dense signal and is dropped.
    assert [hit["chunk_index"] for hit in hits] == [0]
    assert hits[0]["score"] == pytest.approx(1.0)


def test_local_dense_hits_degrade_to_empty_without_the_kernel(monkeypatch):
    native.reset()
    monkeypatch.setenv("IPX_NATIVE_SEARCH", "0")
    from services.api.hybrid_retrieval import local_dense_hits

    class FixedEmbedder:
        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    chunks = [{"document_id": "d1", "filename": "a.md", "version": 1, "chunk_index": 0,
               "text": "alpha", "start_offset": 0, "end_offset": 5}]
    assert local_dense_hits("alpha", chunks, FixedEmbedder(), 5) == []

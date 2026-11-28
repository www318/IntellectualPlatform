from __future__ import annotations

import math


def test_hash_embedding_is_deterministic_and_normalized():
    from services.api.embeddings import HashEmbedder

    embedder = HashEmbedder(32)
    first, second, other = embedder.embed(["企业年假政策", "企业年假政策", "采购合同审批"])
    assert first == second
    assert first != other
    assert abs(math.sqrt(sum(value * value for value in first)) - 1.0) < 1e-9
    assert len(first) == 32


def test_get_embedder_falls_back_to_hash(monkeypatch):
    from services.api import embeddings

    embeddings.reset_embedder_cache()
    monkeypatch.setenv("IPX_EMBEDDING_PROVIDER", "openai")
    monkeypatch.delenv("IPX_EMBEDDING_BASE_URL", raising=False)
    monkeypatch.setenv("IPX_EMBEDDING_DIM", "8")
    embedder = embeddings.get_embedder()
    assert embedder.name == "hash-8" and embedder.dim == 8
    embeddings.reset_embedder_cache()

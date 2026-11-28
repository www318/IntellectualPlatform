from __future__ import annotations


def _hits():
    return [
        {"document_id": "d1", "filename": "a.md", "version": 1, "chunk_index": 0, "text": "first", "score": 0.3},
        {"document_id": "d1", "filename": "a.md", "version": 1, "chunk_index": 1, "text": "second", "score": 0.2},
    ]


def test_identity_reranker_keeps_order():
    from services.api.rerank import IdentityReranker

    hits = _hits()
    assert IdentityReranker().rerank("q", hits, 1) == hits[:1]


def test_http_reranker_reorders(monkeypatch):
    from services.api import rerank

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.1}]}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None):
            return FakeResponse()

    monkeypatch.setattr(rerank.httpx, "Client", FakeClient)
    hits = rerank.HttpReranker("http://rerank").rerank("q", _hits(), 2)
    assert [hit["chunk_index"] for hit in hits] == [1, 0]
    assert hits[0]["rerank_score"] == 0.9


def test_http_reranker_failure_falls_back(monkeypatch):
    from services.api import rerank

    class BrokenClient:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("down")

    monkeypatch.setattr(rerank.httpx, "Client", BrokenClient)
    hits = rerank.HttpReranker("http://rerank").rerank("q", _hits(), 1)
    assert hits == _hits()[:1]

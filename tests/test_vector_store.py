from __future__ import annotations


def _point(tenant: str, kb: str, doc: str, version: int, chunk: int, vector: list[float]):
    from services.api.vector_store import VectorPoint, document_key, point_id

    return VectorPoint(
        id=point_id(doc, version, chunk),
        vector=vector,
        payload={
            "tenant_id": tenant, "knowledge_base_id": kb, "document_id": doc,
            "document_key": document_key(doc, version), "version": version, "chunk_index": chunk,
        },
    )


def test_memory_store_filters_tenant_kb_and_document_key():
    from services.api.vector_store import MemoryVectorStore, document_key

    store = MemoryVectorStore()
    store.ensure(2)
    store.upsert("t1", [_point("t1", "kb1", "d1", 1, 0, [1.0, 0.0])])
    store.upsert("t1", [_point("t1", "kb2", "d2", 1, 0, [1.0, 0.0])])
    store.upsert("t2", [_point("t2", "kb1", "d3", 1, 0, [1.0, 0.0])])

    hits = store.search("t1", "kb1", [1.0, 0.0], 10)
    assert [hit.payload["document_id"] for hit in hits] == ["d1"]

    hits = store.search("t1", "kb1", [1.0, 0.0], 10, {document_key("d1", 2)})
    assert hits == []

    store.upsert("t1", [_point("t1", "kb1", "d1", 1, 0, [1.0, 0.0])])
    assert len(store.points) == 3


def test_memory_store_delete_document():
    from services.api.vector_store import MemoryVectorStore

    store = MemoryVectorStore()
    store.ensure(2)
    store.upsert("t1", [_point("t1", "kb1", "d1", 1, 0, [1.0, 0.0])])
    store.delete_document("t1", "d1")
    assert store.search("t1", "kb1", [1.0, 0.0], 10) == []


def test_dimension_change_is_rejected():
    import pytest
    from services.api.vector_store import MemoryVectorStore

    store = MemoryVectorStore()
    store.ensure(2)
    with pytest.raises(RuntimeError):
        store.ensure(3)

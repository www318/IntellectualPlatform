from __future__ import annotations


class _Indices:
    def __init__(self, exists=False):
        self.existed = exists
        self.created = None

    def exists(self, index):
        return self.existed

    def create(self, index, mappings=None):
        self.created = {"index": index, "mappings": mappings}


class _FakeClient:
    def __init__(self, hits=None):
        self.indices = _Indices()
        self.bulk_calls = []
        self.delete_calls = []
        self.search_calls = []
        self._hits = hits or []

    def bulk(self, operations, refresh=None):
        self.bulk_calls.append(operations)
        self.last_bulk_refresh = refresh

    def delete_by_query(self, index, query, refresh=None, conflicts=None):
        self.delete_calls.append({"index": index, "query": query})

    def search(self, index, query, size):
        self.search_calls.append({"index": index, "query": query, "size": size})
        return {"hits": {"hits": self._hits}}


def test_elastic_store_creates_index_and_upserts_chunks():
    from services.api.lexical_store import ElasticLexicalStore

    client = _FakeClient()
    store = ElasticLexicalStore("http://es", "ipx_chunks", client=client)
    store.upsert_document("t1", "kb1", "d1", 2, "a.md", [(1, 0, 8, "第一段"), (2, 9, 17, "第二段")])
    assert client.indices.created is None  # injected client is treated as ready
    operations = client.bulk_calls[0]
    # IR 子块前面有未索引的父块，索引必须沿用 chunk_index 而不是列表位置。
    assert operations[0]["index"]["_id"] == "d1:2:1"
    assert operations[1]["document_key"] == "d1:2"
    assert operations[1]["tenant_id"] == "t1"
    assert operations[3]["chunk_index"] == 2
    assert len(operations) == 4
    # 每篇强制刷新会让摄取退化为约 1 秒/篇，必须走 ES 的自动刷新。
    assert client.last_bulk_refresh is False


def test_elastic_store_search_maps_hits():
    from services.api.lexical_store import ElasticLexicalStore

    client = _FakeClient(hits=[{
        "_score": 3.2,
        "_source": {
            "document_id": "d1", "filename": "a.md", "version": 2, "chunk_index": 1,
            "text": "年假二十天", "start_offset": 10, "end_offset": 15,
        },
    }])
    store = ElasticLexicalStore("http://es", "ipx_chunks", client=client)
    hits = store.search("t1", "kb1", "年假", 5, {"d1:2"})
    assert hits[0]["chunk_index"] == 1 and hits[0]["score"] == 3.2
    filters = client.search_calls[0]["query"]["bool"]["filter"]
    assert {"terms": {"document_key": ["d1:2"]}} in filters


def test_elastic_store_delete_scopes_by_tenant_and_document():
    from services.api.lexical_store import ElasticLexicalStore

    client = _FakeClient()
    client.indices.existed = True
    ElasticLexicalStore("http://es", "ipx_chunks", client=client).delete_document("t1", "d1")
    filters = client.delete_calls[0]["query"]["bool"]["filter"]
    assert {"term": {"tenant_id": "t1"}} in filters
    assert {"term": {"document_id": "d1"}} in filters


def test_null_store_is_disabled():
    from services.api.lexical_store import NullLexicalStore

    store = NullLexicalStore()
    assert store.enabled is False and store.search("t", "k", "q", 5) == []

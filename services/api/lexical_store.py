from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger("ipx.lexical")


class LexicalStore:
    def ensure(self) -> None: ...

    def upsert_document(self, tenant_id: str, knowledge_base_id: str, document_id: str, version: int, filename: str, chunks: list[tuple[int, int, int, str]]) -> None: ...

    def delete_document(self, tenant_id: str, document_id: str) -> None: ...

    def search(self, tenant_id: str, knowledge_base_id: str, query: str, limit: int, document_keys: set[str] | None = None) -> list[dict]: ...


class NullLexicalStore:
    enabled = False

    def ensure(self) -> None:
        return None

    def upsert_document(self, *args, **kwargs) -> None:
        return None

    def delete_document(self, *args, **kwargs) -> None:
        return None

    def search(self, *args, **kwargs) -> list[dict]:
        return []


_MAPPING = {
    "mappings": {
        "properties": {
            "tenant_id": {"type": "keyword"},
            "knowledge_base_id": {"type": "keyword"},
            "document_id": {"type": "keyword"},
            "document_key": {"type": "keyword"},
            "version": {"type": "integer"},
            "chunk_index": {"type": "integer"},
            "filename": {"type": "keyword"},
            "text": {"type": "text", "analyzer": "standard"},
            "start_offset": {"type": "integer"},
            "end_offset": {"type": "integer"},
        }
    }
}


class ElasticLexicalStore:
    enabled = True

    def __init__(self, url: str, index: str, client: Any | None = None) -> None:
        self.url = url
        self.index = index
        self._client = client
        self._ready = client is not None

    def _connect(self):
        if self._client is None:
            from elasticsearch import Elasticsearch
            self._client = Elasticsearch(self.url, request_timeout=5)
        return self._client

    def ensure(self) -> None:
        if self._ready:
            return
        client = self._connect()
        if not client.indices.exists(index=self.index):
            try:
                client.indices.create(index=self.index, mappings=_MAPPING["mappings"])
            except Exception as error:
                if "resource_already_exists_exception" not in str(error):
                    raise
        self._ready = True

    def upsert_document(self, tenant_id: str, knowledge_base_id: str, document_id: str, version: int, filename: str, chunks: list[tuple[int, int, int, str]]) -> None:
        """``chunks`` are ``(chunk_index, start, end, text)``.

        The index must be the stored chunk index, not the list position: IR
        parent chunks occupy an index without being indexed, so children do
        not start at 0 and dense/lexical hits would not line up.
        """
        if not chunks:
            return
        self.ensure()
        client = self._connect()
        key = f"{document_id}:{version}"
        operations: list[dict] = []
        for chunk_index, start, end, text in chunks:
            operations.append({"index": {"_index": self.index, "_id": f"{key}:{chunk_index}"}})
            operations.append({
                "tenant_id": tenant_id, "knowledge_base_id": knowledge_base_id,
                "document_id": document_id, "document_key": key, "version": version,
                "chunk_index": chunk_index, "filename": filename, "text": text,
                "start_offset": start, "end_offset": end,
            })
        # 不要用 refresh=wait_for：每次强制刷新约 1.2 秒，而 ES 默认 1 秒
        # 自动刷新一次，摄取吞吐会被单文档刷新拖垮。检索可见性最多延迟 1 秒，
        # 对异步摄取是可接受的；需要强一致时由调用方显式 refresh。
        client.bulk(operations=operations, refresh=False)

    def delete_document(self, tenant_id: str, document_id: str) -> None:
        self.ensure()
        client = self._connect()
        if not client.indices.exists(index=self.index):
            return
        client.delete_by_query(
            index=self.index,
            query={"bool": {"filter": [
                {"term": {"tenant_id": tenant_id}},
                {"term": {"document_id": document_id}},
            ]}},
            refresh=True,
            conflicts="proceed",
        )

    def search(self, tenant_id: str, knowledge_base_id: str, query: str, limit: int, document_keys: set[str] | None = None) -> list[dict]:
        if document_keys is not None and not document_keys:
            return []
        self.ensure()
        client = self._connect()
        filters: list[dict] = [
            {"term": {"tenant_id": tenant_id}},
            {"term": {"knowledge_base_id": knowledge_base_id}},
        ]
        if document_keys is not None:
            filters.append({"terms": {"document_key": sorted(document_keys)}})
        result = client.search(
            index=self.index,
            query={"bool": {"filter": filters, "must": [{"match": {"text": query}}]}},
            size=limit,
        )
        hits = []
        for hit in result.get("hits", {}).get("hits", []):
            source = hit.get("_source") or {}
            hits.append({
                "document_id": str(source.get("document_id", "")),
                "filename": str(source.get("filename", "")),
                "version": int(source.get("version") or 0),
                "chunk_index": int(source.get("chunk_index") or 0),
                "text": str(source.get("text", "")),
                "start_offset": int(source.get("start_offset") or 0),
                "end_offset": int(source.get("end_offset") or 0),
                "score": round(float(hit.get("_score") or 0.0), 6),
                "score_breakdown": {"elasticsearch": round(float(hit.get("_score") or 0.0), 6)},
            })
        return hits


_STORE: LexicalStore | None = None


def get_lexical_store() -> LexicalStore:
    global _STORE
    if _STORE is not None:
        return _STORE
    backend = os.getenv("IPX_LEXICAL_BACKEND", "none").strip().lower()
    if backend == "elasticsearch":
        _STORE = ElasticLexicalStore(
            os.getenv("IPX_ELASTICSEARCH_URL", "http://localhost:9200"),
            os.getenv("IPX_ELASTICSEARCH_INDEX", "ipx_chunks"),
        )
    else:
        _STORE = NullLexicalStore()
    return _STORE


def reset_lexical_store() -> None:
    global _STORE
    _STORE = None

from __future__ import annotations

import hashlib
import os
import uuid
from collections import OrderedDict

from services.api.embeddings import Embedder
from services.api.vector_store import VectorPoint, VectorStore, document_key, point_id


def active_documents(db, tenant_id: str, knowledge_base_id: str) -> list[dict]:
    """Latest indexed version per filename, so older uploads never pollute retrieval."""
    from services.api.context_access import ensure_tenant_rows, tenant_of

    tenant_id = tenant_of(tenant_id)
    rows = db.execute(
        "SELECT d.id,d.tenant_id,d.filename,d.version,d.content,d.checksum,d.object_key,d.status,d.chunk_count "
        "FROM documents d JOIN ("
        "  SELECT filename, MAX(version) AS version FROM documents "
        "  WHERE tenant_id=? AND knowledge_base_id=? AND status='indexed' GROUP BY filename"
        ") latest ON d.filename=latest.filename AND d.version=latest.version "
        "WHERE d.tenant_id=? AND d.knowledge_base_id=? AND d.status='indexed'",
        (tenant_id, knowledge_base_id, tenant_id, knowledge_base_id),
    ).fetchall()
    return ensure_tenant_rows(rows, tenant_id)


#: Chunk rows are immutable for a document version, so the version tuple is a
#: safe cache key. Bounded LRU avoids holding every historical knowledge base.
_CHUNK_CACHE: OrderedDict[tuple, list[dict]] = OrderedDict()
_CHUNK_CACHE_LIMIT = max(1, int(os.getenv("IPX_CHUNK_CACHE_ENTRIES", "64")))


def _chunk_cache_key(tenant_id: str, knowledge_base_id: str, documents: list[dict]) -> tuple:
    return (
        str(tenant_id), str(knowledge_base_id),
        tuple(sorted((str(document["id"]), int(document["version"])) for document in documents)),
    )


def load_chunks(db, tenant_id: str, knowledge_base_id: str, documents: list[dict]) -> list[dict]:
    if not documents:
        return []
    versions = {str(document["id"]): int(document["version"]) for document in documents}
    placeholders = ",".join("?" for _ in documents)
    from services.api.context_access import ensure_tenant_rows, tenant_of

    tenant_id = tenant_of(tenant_id)
    cache_key = _chunk_cache_key(tenant_id, knowledge_base_id, documents)
    cached = _CHUNK_CACHE.get(cache_key)
    if cached is not None:
        _CHUNK_CACHE.move_to_end(cache_key)
        return list(cached)
    rows = db.execute(
        "SELECT c.id,c.tenant_id,c.document_id,c.version,c.chunk_index,c.text,c.start_offset,c.end_offset,c.page_start,c.page_end,"
        "c.token_count,c.chunk_kind,c.parent_chunk_index,d.filename "
        "FROM document_chunks c JOIN documents d ON d.id=c.document_id AND d.tenant_id=c.tenant_id "
        f"WHERE c.tenant_id=? AND c.knowledge_base_id=? AND c.document_id IN ({placeholders}) "
        "AND c.chunk_kind <> 'parent'",
        (tenant_id, knowledge_base_id, *versions.keys()),
    ).fetchall()
    rows = ensure_tenant_rows(rows, tenant_id)
    chunks = []
    for row in rows:
        item = dict(row)
        if int(item["version"]) != versions.get(str(item["document_id"])):
            continue
        chunks.append(item)
    chunks.sort(key=lambda item: (str(item["filename"]).casefold(), item["chunk_index"]))
    _CHUNK_CACHE[cache_key] = chunks
    _CHUNK_CACHE.move_to_end(cache_key)
    while len(_CHUNK_CACHE) > _CHUNK_CACHE_LIMIT:
        _CHUNK_CACHE.popitem(last=False)
    return list(chunks)


def replace_document_chunks(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    document_id: str,
    version: int,
    chunks: list[tuple[int, int, str]],
    embedder: Embedder,
    store: VectorStore,
    *,
    page_spans: list[tuple[int, int, int]] | None = None,
) -> int:
    """Persist chunk rows and their vectors for one document version."""
    if not chunks:
        db.execute("DELETE FROM document_chunks WHERE document_id=? AND version=?", (document_id, version))
        db.execute("UPDATE documents SET chunk_count=0 WHERE id=? AND tenant_id=?", (document_id, tenant_id))
        db.commit()
        return 0
    texts = [text for _, _, text in chunks]
    vectors = embedder.embed(texts)
    if len(vectors) != len(chunks):
        raise RuntimeError("embedding provider returned an unexpected number of vectors")
    store.ensure(len(vectors[0]))
    pages = []
    for start, end, _ in chunks:
        overlapping = [number for page_start, page_end, number in (page_spans or []) if page_start < end and page_end > start]
        pages.append((min(overlapping), max(overlapping)) if overlapping else (None, None))
    points = [
        VectorPoint(
            id=point_id(document_id, version, index),
            vector=vector,
            payload={
                "tenant_id": tenant_id,
                "knowledge_base_id": knowledge_base_id,
                "document_id": document_id,
                "document_key": document_key(document_id, version),
                "version": version,
                "chunk_index": index,
                "page_start": pages[index][0],
                "page_end": pages[index][1],
            },
        )
        for index, vector in enumerate(vectors)
    ]
    store.upsert(tenant_id, points)
    db.execute("DELETE FROM document_chunks WHERE document_id=? AND version=?", (document_id, version))
    insert_sql = (
        "INSERT INTO document_chunks(id,tenant_id,knowledge_base_id,document_id,version,chunk_index,text,"
        "start_offset,end_offset,page_start,page_end,token_count,embedding_model,embedding_dim,content_hash) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    )
    for index, (start, end, text) in enumerate(chunks):
        db.execute(insert_sql, (
            str(uuid.uuid4()), tenant_id, knowledge_base_id, document_id, version, index, text,
            start, end, pages[index][0], pages[index][1], len(text.split()), embedder.name, len(vectors[index]),
            hashlib.sha256(text.encode("utf-8")).hexdigest(),
        ))
    db.execute("UPDATE documents SET chunk_count=? WHERE id=? AND tenant_id=?", (len(chunks), document_id, tenant_id))
    db.commit()
    return len(chunks)


def replace_document_chunks_v2(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    document_id: str,
    version: int,
    chunks: list,
    embedder: Embedder,
    store: VectorStore,
) -> int:
    """Persist IR chunks: embed children, store parents without vectors.

    ``chunks`` are ``packages.document_intelligence.Chunk`` objects. Their
    ``start/end`` offsets refer to the canonical IR text, which the caller has
    already stored in ``documents.content``.
    """
    parents = [chunk for chunk in chunks if chunk.kind == "parent"]
    children = [chunk for chunk in chunks if chunk.kind != "parent"]
    if not children:
        raise ValueError("document has no searchable chunks")
    texts = [chunk.text for chunk in children]
    vectors = embedder.embed(texts)
    if len(vectors) != len(children):
        raise RuntimeError("embedding provider returned an unexpected number of vectors")
    store.ensure(len(vectors[0]))
    points = [
        VectorPoint(
            id=point_id(document_id, version, chunk.chunk_index),
            vector=vector,
            payload={
                "tenant_id": tenant_id,
                "knowledge_base_id": knowledge_base_id,
                "document_id": document_id,
                "document_key": document_key(document_id, version),
                "version": version,
                "chunk_index": chunk.chunk_index,
                "parent_chunk_index": chunk.parent_index,
                "page_start": chunk.page_start,
                "page_end": chunk.page_end,
            },
        )
        for chunk, vector in zip(children, vectors)
    ]
    store.upsert(tenant_id, points)
    db.execute("DELETE FROM document_chunks WHERE document_id=? AND version=?", (document_id, version))
    insert_sql = (
        "INSERT INTO document_chunks(id,tenant_id,knowledge_base_id,document_id,version,chunk_index,text,"
        "start_offset,end_offset,page_start,page_end,token_count,embedding_model,embedding_dim,content_hash,"
        "chunk_kind,parent_chunk_index) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    )
    vector_by_index = {chunk.chunk_index: vector for chunk, vector in zip(children, vectors)}
    for chunk in parents:
        db.execute(insert_sql, (
            str(uuid.uuid4()), tenant_id, knowledge_base_id, document_id, version,
            chunk.chunk_index, chunk.text, chunk.start, chunk.end,
            chunk.page_start, chunk.page_end, len(chunk.text.split()), "", 0,
            hashlib.sha256(chunk.text.encode("utf-8")).hexdigest(), "parent", None,
        ))
    for chunk in children:
        vector = vector_by_index[chunk.chunk_index]
        db.execute(insert_sql, (
            str(uuid.uuid4()), tenant_id, knowledge_base_id, document_id, version,
            chunk.chunk_index, chunk.text, chunk.start, chunk.end,
            chunk.page_start, chunk.page_end, len(chunk.text.split()), embedder.name, len(vector),
            hashlib.sha256(chunk.text.encode("utf-8")).hexdigest(), chunk.kind, chunk.parent_index,
        ))
    db.execute(
        "UPDATE documents SET chunk_count=? WHERE id=? AND tenant_id=?",
        (len(children), document_id, tenant_id),
    )
    db.commit()
    return len(children)


def attach_parent_context(db, tenant_id: str, knowledge_base_id: str, hits: list[dict]) -> list[dict]:
    """Attach parent section text to child hits for answer context."""
    keys = {
        (str(hit.get("document_id", "")), int(hit.get("version") or 0), int(hit.get("parent_chunk_index") or -1))
        for hit in hits
        if hit.get("parent_chunk_index") is not None
    }
    if not keys:
        return hits
    document_ids = {key[0] for key in keys}
    placeholders = ",".join("?" for _ in document_ids)
    rows = db.execute(
        "SELECT document_id,version,chunk_index,text FROM document_chunks "
        f"WHERE tenant_id=? AND knowledge_base_id=? AND chunk_kind='parent' AND document_id IN ({placeholders})",
        (tenant_id, knowledge_base_id, *document_ids),
    ).fetchall()
    parent_text = {
        (str(row["document_id"]), int(row["version"]), int(row["chunk_index"])): row["text"]
        for row in rows
    }
    for hit in hits:
        key = (str(hit.get("document_id", "")), int(hit.get("version") or 0), int(hit.get("parent_chunk_index") or -1))
        text = parent_text.get(key)
        if text:
            hit["parent_text"] = text
    return hits

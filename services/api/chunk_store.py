from __future__ import annotations

import hashlib
import uuid

from services.api.embeddings import Embedder
from services.api.vector_store import VectorPoint, VectorStore, document_key, point_id


def active_documents(db, tenant_id: str, knowledge_base_id: str) -> list[dict]:
    """Latest indexed version per filename, so older uploads never pollute retrieval."""
    rows = db.execute(
        "SELECT d.id,d.filename,d.version,d.content,d.checksum,d.object_key,d.status,d.chunk_count "
        "FROM documents d JOIN ("
        "  SELECT filename, MAX(version) AS version FROM documents "
        "  WHERE tenant_id=? AND knowledge_base_id=? AND status='indexed' GROUP BY filename"
        ") latest ON d.filename=latest.filename AND d.version=latest.version "
        "WHERE d.tenant_id=? AND d.knowledge_base_id=? AND d.status='indexed'",
        (tenant_id, knowledge_base_id, tenant_id, knowledge_base_id),
    ).fetchall()
    return [dict(row) for row in rows]


def load_chunks(db, tenant_id: str, knowledge_base_id: str, documents: list[dict]) -> list[dict]:
    if not documents:
        return []
    versions = {str(document["id"]): int(document["version"]) for document in documents}
    placeholders = ",".join("?" for _ in documents)
    rows = db.execute(
        "SELECT c.id,c.document_id,c.version,c.chunk_index,c.text,c.start_offset,c.end_offset,c.page_start,c.page_end,c.token_count,d.filename "
        "FROM document_chunks c JOIN documents d ON d.id=c.document_id AND d.tenant_id=c.tenant_id "
        f"WHERE c.tenant_id=? AND c.knowledge_base_id=? AND c.document_id IN ({placeholders})",
        (tenant_id, knowledge_base_id, *versions.keys()),
    ).fetchall()
    chunks = []
    for row in rows:
        item = dict(row)
        if int(item["version"]) != versions.get(str(item["document_id"])):
            continue
        chunks.append(item)
    chunks.sort(key=lambda item: (str(item["filename"]).casefold(), item["chunk_index"]))
    return chunks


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

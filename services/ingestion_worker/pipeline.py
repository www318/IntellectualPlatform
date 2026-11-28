from __future__ import annotations

import logging
import os
import time

from services.api.ingestion import extract_payload, extract_pdf_pages, pdf_page_spans
from services.api import object_storage
from services.api.chunk_store import replace_document_chunks
from services.api.database import connect
from services.api.embeddings import Embedder, get_embedder
from services.api.lexical_store import get_lexical_store
from services.api.retrieval import split_chunks_with_offsets
from services.api.vector_store import VectorStore, get_vector_store

logger = logging.getLogger("ipx.ingestion")


def index_document(
    db,
    tenant_id: str,
    document_id: str,
    version: int | None = None,
    *,
    embedder: Embedder | None = None,
    store: VectorStore | None = None,
) -> int:
    """Chunk, embed and persist one document version; updates documents.status."""
    row = db.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (document_id, tenant_id)).fetchone()
    if not row:
        raise ValueError(f"document {document_id} was not found for tenant")
    if version is not None and int(row["version"]) != int(version):
        raise ValueError(f"document {document_id} version {row['version']} does not match event version {version}")
    document = dict(row)
    db.execute("UPDATE documents SET status='indexing',index_error='' WHERE id=? AND tenant_id=?", (document_id, tenant_id))
    db.commit()
    try:
        content = document.get("content") or ""
        if not content and document.get("object_key"):
            payload = object_storage.read_object(document["object_key"])
            content, byte_size = extract_payload(
                document["filename"], document["media_type"], payload,
                int(os.getenv("IPX_MAX_UPLOAD_MB", "20")) * 1024 * 1024,
            )
            db.execute("UPDATE documents SET content=?,byte_size=? WHERE id=? AND tenant_id=?", (content, byte_size, document_id, tenant_id))
            db.commit()
        page_spans = []
        if str(document.get("media_type")) == "application/pdf" or str(document.get("filename", "")).lower().endswith(".pdf"):
            try:
                source = object_storage.read_object(document["object_key"])
                page_spans = pdf_page_spans(content, extract_pdf_pages(source))
            except Exception as error:
                logger.warning("PDF page metadata unavailable document=%s: %s", document_id, error)
        if page_spans:
            chunks = [
                (page_start + start, page_start + end, text)
                for page_start, page_end, _ in page_spans
                for start, end, text in split_chunks_with_offsets(content[page_start:page_end])
            ]
        else:
            chunks = split_chunks_with_offsets(content)
        if not chunks:
            raise ValueError("document has no searchable text")
        embedder = embedder or get_embedder()
        store = store or get_vector_store()
        lexical = get_lexical_store()
        store.delete_document(tenant_id, document_id)
        count = replace_document_chunks(
            db, tenant_id, str(document["knowledge_base_id"]), document_id,
            int(document["version"]), chunks, embedder, store, page_spans=page_spans,
        )
        try:
            lexical.delete_document(tenant_id, document_id)
            lexical.upsert_document(
                tenant_id, str(document["knowledge_base_id"]), document_id,
                int(document["version"]), str(document["filename"]), chunks,
            )
        except Exception as error:
            logger.warning("lexical index update failed document=%s: %s", document_id, error)
        db.execute("UPDATE documents SET status='indexed',index_error='' WHERE id=? AND tenant_id=?", (document_id, tenant_id))
        db.commit()
        logger.info("indexed document %s version %s chunks=%d", document_id, document["version"], count)
        return count
    except Exception as error:
        db.rollback()
        db.execute(
            "UPDATE documents SET status='failed',index_error=? WHERE id=? AND tenant_id=?",
            (str(error)[:1000], document_id, tenant_id),
        )
        db.commit()
        raise


def reindex_missing(tenant_id: str | None = None, limit: int = 100, force: bool = False) -> int:
    """Backfill chunk/vector indexes for documents uploaded before hybrid retrieval."""
    db = connect(tenant_id)
    try:
        where, params = "status='indexed'", []
        if not force:
            where += " AND chunk_count=0"
        if tenant_id:
            where += " AND tenant_id=?"
            params.append(tenant_id)
        rows = db.execute(
            f"SELECT id,tenant_id,version FROM documents WHERE {where} ORDER BY created_at LIMIT ?",
            (*params, limit),
        ).fetchall()
        count = 0
        for row in rows:
            try:
                index_document(db, str(row["tenant_id"]), str(row["id"]), int(row["version"]))
                count += 1
            except Exception:
                logger.exception("reindex failed for document %s", row["id"])
        return count
    finally:
        db.close()

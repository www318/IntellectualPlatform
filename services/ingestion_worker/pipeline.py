from __future__ import annotations

import logging
import os
import time

from services.api.ingestion import extract_payload, extract_pdf_pages, pdf_page_spans
from services.api import object_storage
from services.api.chunk_store import replace_document_chunks, replace_document_chunks_v2
from services.api.database import connect
from services.api.embeddings import Embedder, get_embedder
from services.api.lexical_store import get_lexical_store
from services.api.retrieval import split_chunks_with_offsets
from services.api.vector_store import VectorStore, get_vector_store

logger = logging.getLogger("ipx.ingestion")


def _finish_index(db, tenant_id: str, document: dict, count: int) -> int:
    document_id = str(document["id"])
    content = document.get("content") or ""
    # 图谱构建（实体、事实、关系证据）是独立可重试的阶段：这里只投递构建
    # 请求，由 knowledge_graph.worker 消费；与索引状态同一事务提交。
    try:
        from services.knowledge_graph.builder import enqueue_build_request

        enqueue_build_request(
            db, tenant_id, document_id, int(document["version"]),
            knowledge_base_id=str(document.get("knowledge_base_id") or "") or None,
            reason="indexed",
        )
    except Exception as error:
        logger.warning("graph build request failed document=%s: %s", document_id, error)
    try:
        from datetime import datetime

        from services.api.memory_governance import llm_extraction_enabled, propose_llm_candidates

        created_at = document.get("created_at")
        default_from = created_at if isinstance(created_at, datetime) else None
        if llm_extraction_enabled():
            from services.model_gateway.client import get_chat_client

            client = get_chat_client()
            if client is not None:
                propose_llm_candidates(
                    db, tenant_id, document_id, content, client,
                    default_from=default_from,
                )
    except Exception as error:
        logger.warning("llm fact extraction failed document=%s: %s", document_id, error)
    db.execute("UPDATE documents SET status='indexed',index_error='' WHERE id=? AND tenant_id=?", (document_id, tenant_id))
    db.commit()
    logger.info("indexed document %s version %s chunks=%d", document_id, document["version"], count)
    return count


def _index_with_ir(db, tenant_id: str, document: dict, content: str, embedder, store) -> int:
    """Native IR path: parse → IR → parent/child chunks → indexes."""
    from packages.document_intelligence import analyze_pdf, analyze_text, chunk_document, render_text

    document_id = str(document["id"])
    filename = str(document.get("filename") or "")
    media_type = str(document.get("media_type") or "")
    is_pdf = media_type == "application/pdf" or filename.lower().endswith(".pdf")
    if is_pdf and document.get("object_key"):
        payload = object_storage.read_object(document["object_key"])
        ir = analyze_pdf(payload, document_id=document_id, source=filename)
    else:
        ir = analyze_text(content, document_id=document_id, source=filename)
    if not ir.pages:
        raise ValueError("document IR has no pages")
    rendered = render_text(ir)
    if not rendered.text.strip():
        raise ValueError("document has no searchable text")
    chunks = chunk_document(ir)
    if not chunks:
        raise ValueError("document has no searchable chunks")
    db.execute(
        "UPDATE documents SET content=?,ir_json=? WHERE id=? AND tenant_id=?",
        (rendered.text, ir.to_dict(), document_id, tenant_id),
    )
    db.commit()
    document["content"] = rendered.text
    count = replace_document_chunks_v2(
        db, tenant_id, str(document["knowledge_base_id"]), document_id,
        int(document["version"]), chunks, embedder, store,
    )
    lexical = get_lexical_store()
    try:
        lexical.delete_document(tenant_id, document_id)
        lexical.upsert_document(
            tenant_id, str(document["knowledge_base_id"]), document_id,
            int(document["version"]), filename,
            [(chunk.chunk_index, chunk.start, chunk.end, chunk.text) for chunk in chunks if chunk.kind != "parent"],
        )
    except Exception as error:
        logger.warning("lexical index update failed document=%s: %s", document_id, error)
    return _finish_index(db, tenant_id, document, count)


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
        ir_mode = os.getenv("IPX_DOCUMENT_IR", "off").strip().lower()
        if ir_mode not in {"", "off"}:
            embedder = embedder or get_embedder()
            store = store or get_vector_store()
            try:
                store.delete_document(tenant_id, document_id)
                return _index_with_ir(db, tenant_id, document, content, embedder, store)
            except Exception as error:
                if ir_mode == "native":
                    raise
                logger.warning("document IR failed; falling back to flat chunks document=%s: %s", document_id, error)
                db.rollback()
                db.execute(
                    "UPDATE documents SET content=?,ir_json=NULL WHERE id=? AND tenant_id=?",
                    (content, document_id, tenant_id),
                )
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
                int(document["version"]), str(document["filename"]),
                [(index, start, end, text) for index, (start, end, text) in enumerate(chunks)],
            )
        except Exception as error:
            logger.warning("lexical index update failed document=%s: %s", document_id, error)
        return _finish_index(db, tenant_id, document, count)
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

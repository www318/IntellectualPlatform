from __future__ import annotations

import logging
import os
import re

from services.api.chunk_store import active_documents, load_chunks
from services.api.embeddings import Embedder, get_embedder
from services.api.lexical_store import get_lexical_store
from services.api.rerank import Reranker, get_reranker
from services.api.retrieval import bm25_rank, rrf_fuse, search
from services.api.vector_store import VectorStore, document_key, get_vector_store

logger = logging.getLogger("ipx.retrieval")


def prioritize_query_entities(question: str, hits: list[dict]) -> list[dict]:
    """Keep exact model identifiers ahead of merely related vehicle families."""
    identifiers = [re.sub(r"\s+", "", match).casefold() for match in re.findall(r"[\u4e00-\u9fff]{2,8}\s*\d+[A-Za-z0-9]*", question)]
    if not identifiers:
        return hits
    return sorted(
        hits,
        key=lambda hit: (
            -sum(identifier in re.sub(r"\s+", "", str(hit.get("text", ""))).casefold() for identifier in identifiers),
            -float(hit.get("score", 0)),
            int(hit.get("chunk_index", 0)),
        ),
    )


def hybrid_enabled() -> bool:
    return os.getenv("IPX_RETRIEVAL_MODE", "hybrid").strip().lower() != "bm25"


def local_dense_hits(question: str, chunks: list[dict], embedder: Embedder, limit: int) -> list[dict]:
    """Dense ranking without a vector database.

    Used when Qdrant is unreachable but the embedder still works: the cosine
    kernel is the C++ engine in ``engines/cpp-search`` reached through ctypes.
    0.0 is returned when the shared library has not been built, which simply
    leaves the hybrid path lexical-only.
    """
    from services.api import native

    if not native.available()["cosine"]:
        return []
    try:
        vectors = embedder.embed([question] + [str(chunk["text"]) for chunk in chunks])
    except Exception as error:
        logger.warning("local dense scoring failed: %s", error)
        return []
    if len(vectors) != len(chunks) + 1:
        return []
    query_vector = vectors[0]
    scored: list[dict] = []
    for chunk, vector in zip(chunks, vectors[1:]):
        score = native.cosine_similarity(query_vector, vector)
        if not score:
            continue
        scored.append({
            "document_id": str(chunk["document_id"]), "filename": chunk["filename"],
            "version": int(chunk["version"]), "chunk_index": int(chunk["chunk_index"]),
            "text": chunk["text"],
            "start_offset": chunk["start_offset"], "end_offset": chunk["end_offset"],
            "page_start": chunk.get("page_start"), "page_end": chunk.get("page_end"),
            "score": round(score, 6), "score_breakdown": {"dense": round(score, 6)},
        })
    scored.sort(key=lambda hit: (-hit["score"], hit["filename"].casefold(), hit["chunk_index"]))
    return scored[:limit]


def _legacy_hits(db, tenant_id: str, knowledge_base_id: str, question: str, limit: int) -> list[dict]:
    documents = active_documents(db, tenant_id, knowledge_base_id)
    if not documents:
        return []
    versions = {str(document["id"]): int(document["version"]) for document in documents}
    hits = search(question, documents, limit=limit)
    for hit in hits:
        hit.setdefault("version", versions.get(str(hit["document_id"]), 0))
    return hits


def retrieve(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    question: str,
    limit: int = 5,
    *,
    embedder: Embedder | None = None,
    store: VectorStore | None = None,
    reranker: Reranker | None = None,
) -> list[dict]:
    """Hybrid retrieval with graceful degradation to legacy BM25."""
    try:
        if not hybrid_enabled():
            return _legacy_hits(db, tenant_id, knowledge_base_id, question, limit)
        documents = active_documents(db, tenant_id, knowledge_base_id)
        if not documents:
            return []
        chunks = load_chunks(db, tenant_id, knowledge_base_id, documents)
        if not chunks:
            return _legacy_hits(db, tenant_id, knowledge_base_id, question, limit)

        embedder = embedder or get_embedder()
        store = store or get_vector_store()
        reranker = reranker or get_reranker()
        candidate_limit = max(limit * 4, 20)
        allowed = {document_key(str(document["id"]), int(document["version"])) for document in documents}
        by_key = {
            (str(chunk["document_id"]), int(chunk["version"]), int(chunk["chunk_index"])): chunk
            for chunk in chunks
        }
        dense_hits: list[dict] = []
        try:
            vector = embedder.embed([question])[0]
            store.ensure(len(vector))
            for hit in store.search(tenant_id, knowledge_base_id, vector, candidate_limit, allowed):
                payload = hit.payload
                key = (str(payload.get("document_id", "")), int(payload.get("version") or 0), int(payload.get("chunk_index") or 0))
                chunk = by_key.get(key)
                if not chunk:
                    continue
                dense_hits.append({
                    "document_id": key[0], "filename": chunk["filename"], "version": key[1],
                    "chunk_index": key[2], "text": chunk["text"],
                    "start_offset": chunk["start_offset"], "end_offset": chunk["end_offset"],
                    "page_start": chunk.get("page_start"), "page_end": chunk.get("page_end"),
                    "score": hit.score, "score_breakdown": {"dense": hit.score},
                })
        except Exception as error:
            logger.warning("dense retrieval unavailable; scoring locally: %s", error)
            dense_hits = local_dense_hits(question, chunks, embedder, candidate_limit)

        lexical_hits: list[dict] | None = None
        lexical = get_lexical_store()
        if lexical.enabled:
            try:
                lexical_hits = []
                for hit in lexical.search(tenant_id, knowledge_base_id, question, candidate_limit, allowed):
                    key = (str(hit.get("document_id", "")), int(hit.get("version") or 0), int(hit.get("chunk_index") or 0))
                    chunk = by_key.get(key)
                    if not chunk:
                        continue
                    lexical_hits.append({
                        "document_id": key[0], "filename": chunk["filename"], "version": key[1],
                        "chunk_index": key[2], "text": chunk["text"],
                        "start_offset": chunk["start_offset"], "end_offset": chunk["end_offset"],
                        "page_start": chunk.get("page_start"), "page_end": chunk.get("page_end"),
                        "score": hit.get("score", 0.0), "score_breakdown": hit.get("score_breakdown", {}),
                    })
            except Exception as error:
                logger.warning("elasticsearch lexical retrieval failed; using local BM25: %s", error)
                lexical_hits = None
        if lexical_hits is None:
            lexical_hits = bm25_rank(question, chunks, candidate_limit)
        if dense_hits and lexical_hits:
            fused = rrf_fuse([lexical_hits, dense_hits], k=int(os.getenv("IPX_RRF_K", "60")), weights=[1.0, 1.0])
        else:
            fused = dense_hits or lexical_hits
        if not fused:
            return []
        return reranker.rerank(question, prioritize_query_entities(question, fused), limit)
    except Exception as error:
        logger.warning("hybrid retrieval failed; falling back to legacy search: %s", error)
        return _legacy_hits(db, tenant_id, knowledge_base_id, question, limit)

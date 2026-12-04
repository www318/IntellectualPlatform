from __future__ import annotations

import logging
import os
import re

from services.api.chunk_store import active_documents, attach_parent_context, load_chunks
from services.api.embeddings import Embedder, get_embedder
from services.api.graph_retrieval import enabled as graph_enabled, expand_hits
from services.api.lexical_store import get_lexical_store
from services.api.rerank import Reranker, get_reranker
from services.api.retrieval import bm25_rank, rrf_fuse, search
from services.api.vector_store import VectorStore, document_key, get_vector_store
from services.observability import record_exception, span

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
    user_id: str | None = None,
    embedder: Embedder | None = None,
    store: VectorStore | None = None,
    reranker: Reranker | None = None,
) -> list[dict]:
    """Hybrid retrieval with graceful degradation to legacy BM25.

    租户过滤统一入口（P0）：``tenant_id`` 经 ``tenant_of`` 规范化（可传
    ``ContextAccess``），出口经 ``ensure_tenant_rows`` 校验结果行租户。
    传入 ``user_id`` 时按文档 ACL 再收口（fail-closed）——用户面调用必传，
    系统/Worker 路径（``user_id=None``）不做过滤。
    """
    from services.api.context_access import ensure_tenant_rows, tenant_of
    from services.api.document_acl import filter_visible_hits

    tenant_id = tenant_of(tenant_id)
    with span("ipx.retrieval.hybrid", {
        "ipx.tenant_id": tenant_id,
        "ipx.knowledge_base_id": knowledge_base_id,
        "ipx.limit": limit,
        "ipx.graph_enabled": graph_enabled(),
    }) as current:
        try:
            hits = _retrieve_hits(
                db, tenant_id, knowledge_base_id, question, limit,
                embedder=embedder, store=store, reranker=reranker, current=current,
                user_id=user_id,
            )
            if user_id:
                hits = filter_visible_hits(db, tenant_id, user_id, hits)
            if current is not None:
                current.set_attribute("ipx.hit_count", len(hits))
                current.set_attribute("ipx.top_score", float(hits[0].get("score", 0)) if hits else 0.0)
            return ensure_tenant_rows(hits, tenant_id, key="tenant_id")
        except Exception as error:
            record_exception(current, error)
            raise


def _retrieve_hits(
    db,
    tenant_id: str,
    knowledge_base_id: str,
    question: str,
    limit: int,
    *,
    embedder: Embedder | None,
    store: VectorStore | None,
    reranker: Reranker | None,
    current=None,
    user_id: str | None = None,
) -> list[dict]:
    def attribute(name: str, value) -> None:
        if current is not None:
            current.set_attribute(name, value)

    try:
        if not hybrid_enabled():
            attribute("ipx.retrieval.mode", "bm25")
            return expand_hits(
                db, tenant_id, knowledge_base_id, question,
                _legacy_hits(db, tenant_id, knowledge_base_id, question, limit), limit,
                user_id=user_id,
            )
        attribute("ipx.retrieval.mode", "hybrid")
        documents = active_documents(db, tenant_id, knowledge_base_id)
        if not documents:
            return []
        chunks = load_chunks(db, tenant_id, knowledge_base_id, documents)
        if not chunks:
            attribute("ipx.retrieval.mode", "bm25-fallback")
            return expand_hits(
                db, tenant_id, knowledge_base_id, question,
                _legacy_hits(db, tenant_id, knowledge_base_id, question, limit), limit,
                user_id=user_id,
            )

        embedder = embedder or get_embedder()
        store = store or get_vector_store()
        reranker = reranker or get_reranker()
        candidate_limit = max(limit * 4, 20)
        attribute("ipx.candidate_limit", candidate_limit)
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
        attribute("ipx.dense_hits", len(dense_hits))
        attribute("ipx.lexical_hits", len(lexical_hits))
        if dense_hits and lexical_hits:
            fused = rrf_fuse([lexical_hits, dense_hits], k=int(os.getenv("IPX_RRF_K", "60")), weights=[1.0, 1.0])
        else:
            fused = dense_hits or lexical_hits
        if not fused:
            return []
        ranked = reranker.rerank(question, prioritize_query_entities(question, fused), limit)
        ranked = attach_parent_context(db, tenant_id, knowledge_base_id, ranked)
        return expand_hits(
            db, tenant_id, knowledge_base_id, question, ranked, limit,
            user_id=user_id,
        )
    except Exception as error:
        logger.warning("hybrid retrieval failed; falling back to legacy search: %s", error)
        if current is not None:
            current.set_attribute("ipx.retrieval.mode", "legacy-fallback")
        return expand_hits(
            db, tenant_id, knowledge_base_id, question,
            _legacy_hits(db, tenant_id, knowledge_base_id, question, limit), limit,
            user_id=user_id,
        )

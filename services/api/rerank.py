from __future__ import annotations

import logging
import os
from typing import Any

import httpx

logger = logging.getLogger("ipx.rerank")


class Reranker:
    def rerank(self, query: str, hits: list[dict], limit: int) -> list[dict]: ...


class IdentityReranker:
    def rerank(self, query: str, hits: list[dict], limit: int) -> list[dict]:
        return hits[:limit]


class HttpReranker:
    """TEI / Jina-style rerank endpoint. Failures degrade to the fused order."""

    def __init__(self, url: str, model: str = "", timeout: float = 5.0) -> None:
        self.url = url
        self.model = model
        self.timeout = timeout

    def rerank(self, query: str, hits: list[dict], limit: int) -> list[dict]:
        if not hits:
            return []
        body: dict[str, Any] = {"query": query, "documents": [hit["text"] for hit in hits], "top_n": limit}
        if self.model:
            body["model"] = self.model
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(self.url, json=body)
                response.raise_for_status()
                results = response.json().get("results") or []
        except Exception as error:
            logger.warning("rerank request failed; using fused order: %s", error)
            return hits[:limit]
        reranked = []
        for result in results[:limit]:
            index = int(result.get("index", -1))
            if 0 <= index < len(hits):
                hit = dict(hits[index])
                if "relevance_score" in result:
                    hit["rerank_score"] = round(float(result["relevance_score"]), 6)
                reranked.append(hit)
        return reranked or hits[:limit]


_RERANKER: Reranker | None = None


def get_reranker() -> Reranker:
    global _RERANKER
    if _RERANKER is not None:
        return _RERANKER
    enabled = os.getenv("IPX_RERANK_ENABLED", "false").lower() in {"1", "true", "yes"}
    url = os.getenv("IPX_RERANK_URL", "").strip()
    if enabled and url:
        _RERANKER = HttpReranker(url, os.getenv("IPX_RERANK_MODEL", ""))
    else:
        _RERANKER = IdentityReranker()
    return _RERANKER


def reset_reranker() -> None:
    global _RERANKER
    _RERANKER = None

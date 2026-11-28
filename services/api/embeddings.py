from __future__ import annotations

import hashlib
import logging
import os
import re
from typing import Protocol

import httpx

logger = logging.getLogger("ipx.embeddings")

WORD = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _features(text: str) -> list[str]:
    lowered = " ".join(text.lower().split())
    tokens = WORD.findall(lowered)
    compact = lowered.replace(" ", "")
    grams = [f"c:{compact[index:index + 3]}" for index in range(max(0, len(compact) - 2))]
    return [f"w:{token}" for token in tokens] + grams


class HashEmbedder:
    """Deterministic offline embedder used when no embedding service is configured.

    It hashes word and character-trigram features into fixed buckets, which keeps
    the retrieval pipeline testable without network access. It is not a semantic
    model: quality improves only after pointing IPX_EMBEDDING_* at a real service.
    """

    def __init__(self, dim: int = 256) -> None:
        if dim <= 0:
            raise ValueError("embedding dimension must be positive")
        self.dim = dim
        self.name = f"hash-{dim}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * self.dim
            for feature in _features(text):
                digest = int.from_bytes(hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest(), "big")
                index = digest % self.dim
                vector[index] += 1.0 if (digest >> 63) & 1 else -1.0
            vectors.append(_normalize(vector))
        return vectors


class OpenAIEmbedder:
    def __init__(self, base_url: str, api_key: str, model: str, dim: int = 0, timeout: float = 10.0, batch_size: int = 64) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.dim = dim
        self.timeout = timeout
        self.batch_size = batch_size
        self.name = model

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        with httpx.Client(timeout=self.timeout) as client:
            for start in range(0, len(texts), self.batch_size):
                batch = texts[start:start + self.batch_size]
                response = client.post(
                    f"{self.base_url}/embeddings",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={"model": self.model, "input": batch},
                )
                if response.status_code in {429, 500, 502, 503, 504}:
                    response = client.post(
                        f"{self.base_url}/embeddings",
                        headers={"Authorization": f"Bearer {self.api_key}"},
                        json={"model": self.model, "input": batch},
                    )
                response.raise_for_status()
                data = response.json().get("data") or []
                ordered = sorted(data, key=lambda item: int(item.get("index", 0)))
                if len(ordered) != len(batch):
                    raise RuntimeError("embedding provider returned an unexpected number of vectors")
                batch_vectors = [list(map(float, item["embedding"])) for item in ordered]
                self.dim = len(batch_vectors[0])
                vectors.extend(batch_vectors)
        return vectors


def _normalize(vector: list[float]) -> list[float]:
    norm = sum(value * value for value in vector) ** 0.5
    if norm <= 0:
        return vector
    return [value / norm for value in vector]


_CACHE: dict[tuple[str, int, str, str], Embedder] = {}


def get_embedder() -> Embedder:
    provider = os.getenv("IPX_EMBEDDING_PROVIDER", "hash").strip().lower() or "hash"
    dim = int(os.getenv("IPX_EMBEDDING_DIM", "256"))
    base_url = os.getenv("IPX_EMBEDDING_BASE_URL", "").rstrip("/")
    api_key = os.getenv("IPX_EMBEDDING_API_KEY", "")
    model = os.getenv("IPX_EMBEDDING_MODEL", "")
    if provider == "openai" and base_url and model:
        cache_key = (provider, dim, model, base_url)
        if cache_key not in _CACHE:
            _CACHE[cache_key] = OpenAIEmbedder(base_url, api_key, model, dim)
        return _CACHE[cache_key]
    if provider != "hash":
        logger.warning("embedding provider %s is not fully configured; falling back to hash embedder", provider)
    cache_key = ("hash", dim, "", "")
    if cache_key not in _CACHE:
        _CACHE[cache_key] = HashEmbedder(dim)
    return _CACHE[cache_key]


def reset_embedder_cache() -> None:
    _CACHE.clear()

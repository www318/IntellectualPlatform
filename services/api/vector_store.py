from __future__ import annotations

import math
import os
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class VectorPoint:
    id: str
    vector: list[float]
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VectorHit:
    id: str
    score: float
    payload: dict[str, Any]


class VectorStore(Protocol):
    def ensure(self, dim: int) -> None: ...

    def upsert(self, tenant_id: str, points: list[VectorPoint]) -> None: ...

    def delete_document(self, tenant_id: str, document_id: str) -> None: ...

    def search(self, tenant_id: str, kb_id: str, vector: list[float], limit: int, document_keys: set[str] | None = None) -> list[VectorHit]: ...

    def all_point_ids(self, tenant_id: str) -> set[str]: ...

    def delete_points(self, tenant_id: str, ids: list[str]) -> int: ...

    #: 服务维护通道（漂移对账专用，服务身份调用）；租户代码禁止使用。
    def all_point_ids_service(self) -> set[str]: ...

    def delete_points_service(self, ids: list[str]) -> int: ...


def _validate_payload_tenants(tenant_id: str, points: list[VectorPoint]) -> None:
    """payload.tenant_id 必须等于写入参数（Batch 2：向量写入不许跨租户）。"""
    for point in points:
        payload_tenant = point.payload.get("tenant_id")
        if str(payload_tenant) != str(tenant_id):
            raise ValueError(
                f"vector point {point.id} payload tenant {payload_tenant} "
                f"does not match write tenant {tenant_id}"
            )


def point_id(document_id: str, version: int, chunk_index: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{document_id}:{version}:{chunk_index}"))


def document_key(document_id: str, version: int) -> str:
    return f"{document_id}:{version}"


class MemoryVectorStore:
    """In-process cosine store used by tests and when no Qdrant is configured."""

    def __init__(self) -> None:
        self.dim = 0
        self.points: dict[str, VectorPoint] = {}

    def ensure(self, dim: int) -> None:
        if self.dim and self.dim != dim:
            raise RuntimeError(f"vector dimension changed from {self.dim} to {dim}; reindex required")
        self.dim = dim

    def upsert(self, tenant_id: str, points: list[VectorPoint]) -> None:
        _validate_payload_tenants(tenant_id, points)
        for point in points:
            self.points[point.id] = point

    def delete_document(self, tenant_id: str, document_id: str) -> None:
        for key, point in list(self.points.items()):
            if point.payload.get("tenant_id") == tenant_id and point.payload.get("document_id") == document_id:
                del self.points[key]

    def search(self, tenant_id: str, kb_id: str, vector: list[float], limit: int, document_keys: set[str] | None = None) -> list[VectorHit]:
        hits = []
        for point in self.points.values():
            payload = point.payload
            if payload.get("tenant_id") != tenant_id or payload.get("knowledge_base_id") != kb_id:
                continue
            if document_keys is not None and payload.get("document_key") not in document_keys:
                continue
            score = _cosine(vector, point.vector)
            hits.append(VectorHit(id=point.id, score=round(score, 6), payload=payload))
        hits.sort(key=lambda hit: (-hit.score, hit.id))
        return hits[:limit]

    def all_point_ids(self, tenant_id: str) -> set[str]:
        return {
            key for key, point in self.points.items()
            if point.payload.get("tenant_id") == tenant_id
        }

    def delete_points(self, tenant_id: str, ids: list[str]) -> int:
        removed = 0
        for identifier in ids:
            point = self.points.get(identifier)
            if point is not None and point.payload.get("tenant_id") == tenant_id:
                del self.points[identifier]
                removed += 1
        return removed

    def all_point_ids_service(self) -> set[str]:
        return set(self.points)

    def delete_points_service(self, ids: list[str]) -> int:
        removed = 0
        for identifier in ids:
            if self.points.pop(identifier, None) is not None:
                removed += 1
        return removed


class QdrantVectorStore:
    def __init__(self, url: str, collection: str) -> None:
        self.url = url
        self.collection = collection
        self.dim = 0
        self._client = None

    def _connect(self):
        if self._client is None:
            from qdrant_client import QdrantClient
            self._client = QdrantClient(url=self.url, timeout=10)
        return self._client

    @property
    def collection_name(self) -> str:
        return f"{self.collection}_{self.dim}" if self.dim else self.collection

    def ensure(self, dim: int) -> None:
        from qdrant_client.http import models as qmodels
        client = self._connect()
        self.dim = dim
        name = self.collection_name
        if client.collection_exists(name):
            info = client.get_collection(name)
            size = info.config.params.vectors.size
            if int(size) != dim:
                raise RuntimeError(f"Qdrant collection {name} has dimension {size}, expected {dim}; reindex required")
            return
        client.create_collection(name, vectors_config=qmodels.VectorParams(size=dim, distance=qmodels.Distance.COSINE))

    def upsert(self, tenant_id: str, points: list[VectorPoint]) -> None:
        from qdrant_client.http import models as qmodels
        _validate_payload_tenants(tenant_id, points)
        client = self._connect()
        client.upsert(
            self.collection_name,
            points=[qmodels.PointStruct(id=point.id, vector=point.vector, payload=point.payload) for point in points],
            wait=True,
        )

    def delete_document(self, tenant_id: str, document_id: str) -> None:
        from qdrant_client.http import models as qmodels
        client = self._connect()
        if not client.collection_exists(self.collection_name):
            return
        client.delete(
            self.collection_name,
            points_selector=qmodels.FilterSelector(filter=qmodels.Filter(must=[
                qmodels.FieldCondition(key="tenant_id", match=qmodels.MatchValue(value=tenant_id)),
                qmodels.FieldCondition(key="document_id", match=qmodels.MatchValue(value=document_id)),
            ])),
            wait=True,
        )

    def _scroll_ids(self, tenant_filter) -> set[str]:
        client = self._connect()
        if not client.collection_exists(self.collection_name):
            return set()
        identifiers: set[str] = set()
        offset = None
        while True:
            batch, offset = client.scroll(
                self.collection_name,
                limit=512,
                offset=offset,
                scroll_filter=tenant_filter,
                with_payload=False,
                with_vectors=False,
            )
            identifiers.update(str(point.id) for point in batch)
            if offset is None:
                break
        return identifiers

    def all_point_ids(self, tenant_id: str) -> set[str]:
        """租户域内的全部点 id（payload.tenant_id 过滤，point id 不能绕过租户）。"""
        from qdrant_client.http import models as qmodels
        return self._scroll_ids(qmodels.Filter(must=[
            qmodels.FieldCondition(key="tenant_id", match=qmodels.MatchValue(value=tenant_id)),
        ]))

    def all_point_ids_service(self) -> set[str]:
        """Every point id in the collection, for drift reconciliation.

        Service-maintenance channel (service identity only). Deliberately does
        not depend on ``self.dim``: a fresh process has not embedded anything
        yet, and reconciliation must still see the collection.
        """
        return self._scroll_ids(None)

    def delete_points(self, tenant_id: str, ids: list[str]) -> int:
        """按 id 删除，但强制叠加租户过滤：id 命中他租户点时不动。"""
        from qdrant_client.http import models as qmodels
        if not ids:
            return 0
        client = self._connect()
        if not client.collection_exists(self.collection_name):
            return 0
        scoped = qmodels.Filter(must=[
            qmodels.HasIdCondition(has_id=list(ids)),
            qmodels.FieldCondition(key="tenant_id", match=qmodels.MatchValue(value=tenant_id)),
        ])
        matched = self._scroll_ids(scoped)
        if not matched:
            return 0
        client.delete(
            self.collection_name,
            points_selector=qmodels.FilterSelector(filter=scoped),
            wait=True,
        )
        return len(matched)

    def delete_points_service(self, ids: list[str]) -> int:
        from qdrant_client.http import models as qmodels
        if not ids:
            return 0
        client = self._connect()
        if not client.collection_exists(self.collection_name):
            return 0
        client.delete(
            self.collection_name,
            points_selector=qmodels.PointIdsList(points=list(ids)),
            wait=True,
        )
        return len(ids)

    def search(self, tenant_id: str, kb_id: str, vector: list[float], limit: int, document_keys: set[str] | None = None) -> list[VectorHit]:
        from qdrant_client.http import models as qmodels
        if not self.dim:
            self.ensure(len(vector))
        client = self._connect()
        if not client.collection_exists(self.collection_name):
            return []
        must = [
            qmodels.FieldCondition(key="tenant_id", match=qmodels.MatchValue(value=tenant_id)),
            qmodels.FieldCondition(key="knowledge_base_id", match=qmodels.MatchValue(value=kb_id)),
        ]
        if document_keys is not None:
            if not document_keys:
                return []
            must.append(qmodels.FieldCondition(key="document_key", match=qmodels.MatchAny(any=list(document_keys))))
        result = client.query_points(
            self.collection_name,
            query=vector,
            query_filter=qmodels.Filter(must=must),
            limit=limit,
            with_payload=True,
        )
        return [VectorHit(id=str(point.id), score=float(point.score), payload=dict(point.payload or {})) for point in result.points]


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


_STORE: VectorStore | None = None


def get_vector_store() -> VectorStore:
    global _STORE
    if _STORE is not None:
        return _STORE
    backend = os.getenv("IPX_VECTOR_BACKEND", "memory").strip().lower() or "memory"
    if backend == "qdrant":
        _STORE = QdrantVectorStore(
            os.getenv("IPX_QDRANT_URL", "http://localhost:6333"),
            os.getenv("IPX_QDRANT_COLLECTION", "ipx_chunks"),
        )
    else:
        _STORE = MemoryVectorStore()
    return _STORE


def reset_vector_store() -> None:
    global _STORE
    _STORE = None

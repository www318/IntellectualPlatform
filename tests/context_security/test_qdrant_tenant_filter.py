"""Batch 2：Qdrant 向量存储的租户过滤（真实 Qdrant，测试专属隔离集合）。

攻击面：拿着他租户的 point id 做定向删除（point id 是确定性 uuid5，可被
猜测/泄露）；payload 写入时冒充他租户；按 id 过滤的读取绕过租户过滤。
防线：delete_points 强制叠加 tenant 过滤；upsert 校验 payload.tenant_id；
all_point_ids 按租户分域；搜索本就带租户过滤。

无 Qdrant 服务时整文件跳过（CI 无 Qdrant 不假红）。
"""
from __future__ import annotations

import os
import socket
import uuid

import pytest

from services.api.vector_store import QdrantVectorStore, VectorPoint

QDRANT_URL = os.getenv("IPX_QDRANT_URL", "http://localhost:6333")
DIM = 4


def _qdrant_reachable() -> bool:
    host = QDRANT_URL.split("://", 1)[-1].split("/", 1)[0]
    hostname, _, port = host.partition(":")
    try:
        with socket.create_connection((hostname or "localhost", int(port or "6333")), timeout=2):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not _qdrant_reachable(), reason=f"Qdrant not reachable at {QDRANT_URL}"
)


@pytest.fixture()
def store():
    isolated = f"ipx_security_{uuid.uuid4().hex[:12]}"
    backend = QdrantVectorStore(QDRANT_URL, isolated)
    backend.ensure(DIM)
    try:
        yield backend
    finally:
        client = backend._connect()
        if client.collection_exists(backend.collection_name):
            client.delete_collection(backend.collection_name)


def _point(tenant_id: str, document_id: str, vector: list[float]) -> VectorPoint:
    return VectorPoint(
        id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{tenant_id}:{document_id}:0")),
        vector=vector,
        payload={
            "tenant_id": tenant_id,
            "knowledge_base_id": "kb",
            "document_id": document_id,
            "document_key": f"{document_id}:0",
        },
    )


def test_search_never_returns_other_tenant_points(store):
    tenant_a, tenant_b = str(uuid.uuid4()), str(uuid.uuid4())
    store.upsert(tenant_a, [_point(tenant_a, "doc-a", [1.0, 0.0, 0.0, 0.0])])
    store.upsert(tenant_b, [_point(tenant_b, "doc-b", [1.0, 0.0, 0.0, 0.0])])

    hits = store.search(tenant_a, "kb", [1.0, 0.0, 0.0, 0.0], 10)
    assert [hit.payload["document_id"] for hit in hits] == ["doc-a"]


def test_point_ids_cannot_delete_across_tenants(store):
    tenant_a, tenant_b = str(uuid.uuid4()), str(uuid.uuid4())
    point_a = _point(tenant_a, "doc-a", [1.0, 0.0, 0.0, 0.0])
    point_b = _point(tenant_b, "doc-b", [0.0, 1.0, 0.0, 0.0])
    store.upsert(tenant_a, [point_a])
    store.upsert(tenant_b, [point_b])

    # 攻击：A 用 B 的 point id 调 delete_points → 一个也删不掉。
    assert store.delete_points(tenant_a, [point_b.id]) == 0
    assert point_b.id in store.all_point_ids_service()

    # 自己的点正常删除。
    assert store.delete_points(tenant_a, [point_a.id]) == 1
    assert point_a.id not in store.all_point_ids_service()
    assert point_b.id in store.all_point_ids_service()


def test_all_point_ids_is_tenant_scoped(store):
    tenant_a, tenant_b = str(uuid.uuid4()), str(uuid.uuid4())
    point_a = _point(tenant_a, "doc-a", [1.0, 0.0, 0.0, 0.0])
    point_b = _point(tenant_b, "doc-b", [0.0, 1.0, 0.0, 0.0])
    store.upsert(tenant_a, [point_a])
    store.upsert(tenant_b, [point_b])

    assert store.all_point_ids(tenant_a) == {point_a.id}
    assert store.all_point_ids(tenant_b) == {point_b.id}
    # 服务维护通道（对账用）仍看全集。
    assert store.all_point_ids_service() >= {point_a.id, point_b.id}


def test_upsert_rejects_payload_tenant_mismatch(store):
    tenant_a, tenant_b = str(uuid.uuid4()), str(uuid.uuid4())
    forgery = _point(tenant_b, "doc-forged", [1.0, 0.0, 0.0, 0.0])
    with pytest.raises(ValueError):
        store.upsert(tenant_a, [forgery])
    assert store.all_point_ids_service() == set()


def test_delete_document_never_crosses_tenants(store):
    tenant_a, tenant_b = str(uuid.uuid4()), str(uuid.uuid4())
    point_b = _point(tenant_b, "shared-doc-name", [1.0, 0.0, 0.0, 0.0])
    store.upsert(tenant_b, [point_b])

    store.delete_document(tenant_a, "shared-doc-name")
    assert point_b.id in store.all_point_ids_service()

    store.delete_document(tenant_b, "shared-doc-name")
    assert point_b.id not in store.all_point_ids_service()

#!/usr/bin/env python3
"""1k 文档容量基线：filesystem Connector → 摄取 → 混合检索 → 问答。

必须在 API 容器内运行：同步请求会等所有文档的内联索引完成，edge 的 120s
读超时不够；容器内还能直接连 PostgreSQL / Qdrant / Elasticsearch 取容量指标。

用法::

    docker exec -i ipx-api-2 python - < scripts/capacity_smoke.py -- --documents 1000
    docker exec -i ipx-api-2 python - < scripts/capacity_smoke.py -- --documents 200 --keep
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from services.api.database import connect
from services.api.hybrid_retrieval import retrieve

BASE = os.getenv("IPX_CAPACITY_API", "http://api:8000")
DATA_ROOT = Path(os.getenv("IPX_CAPACITY_DATA_ROOT", "/app/data"))
QUESTION = "员工年假有多少天？"
ANSWER = "员工每年享有十五天年假，入职满五年后增加至二十天。"


def _request(client: httpx.Client, method: str, path: str, **kwargs) -> dict:
    response = client.request(method, path, **kwargs)
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {path} → HTTP {response.status_code}: {response.text[:300]}")
    return response.json() if response.content else {}


def _write_documents(root: Path, count: int) -> None:
    root.mkdir(parents=True, exist_ok=True)
    filler = "本制度适用于公司各部门，具体执行以人力资源部解释为准。" * 12
    for index in range(count):
        body = [f"# 管理制度 {index:04d}", "", f"第 {index} 号制度说明。", "", filler]
        if index == 0:
            body += ["", "## 年假", "", ANSWER]
        (root / f"doc-{index:04d}.md").write_text("\n".join(body) + "\n", encoding="utf-8")


def _document_counts(db, knowledge_base_id: str) -> dict[str, int]:
    row = db.execute(
        "SELECT count(*) AS total, "
        "count(*) FILTER (WHERE status='indexed') AS indexed, "
        "count(*) FILTER (WHERE status='failed') AS failed "
        "FROM documents WHERE knowledge_base_id=?",
        (knowledge_base_id,),
    ).fetchone()
    return {"total": int(row["total"]), "indexed": int(row["indexed"]), "failed": int(row["failed"])}


def _index_stats(client: httpx.Client, tenant_id: str) -> dict[str, int | None]:
    """按租户精确统计，避免其他租户数据和 Qdrant 的缓存计数干扰。"""
    stats: dict[str, int | None] = {"qdrant_points": None, "elasticsearch_docs": None}
    qdrant = os.getenv("IPX_QDRANT_URL", "").strip()
    collection = os.getenv("IPX_QDRANT_COLLECTION", "ipx_chunks").strip()
    if qdrant:
        try:
            names = client.get(f"{qdrant}/collections", timeout=10).json()["result"]["collections"]
            points = 0
            for item in names:
                name = str(item.get("name", ""))
                if not (name == collection or name.startswith(f"{collection}_")):
                    continue
                response = client.post(
                    f"{qdrant}/collections/{name}/points/count",
                    json={
                        "filter": {"must": [{"key": "tenant_id", "match": {"value": tenant_id}}]},
                        "exact": True,
                    },
                    timeout=10,
                )
                points += int(response.json()["result"]["count"])
            stats["qdrant_points"] = points
        except Exception as error:  # 指标缺失不应让容量测试失败
            print(f"warning: qdrant stats failed: {error}")
    elastic = os.getenv("IPX_ELASTICSEARCH_URL", "").strip()
    index = os.getenv("IPX_ELASTICSEARCH_INDEX", "ipx_chunks").strip()
    if elastic:
        try:
            response = client.post(
                f"{elastic}/{index}/_count",
                json={"query": {"term": {"tenant_id": tenant_id}}},
                timeout=10,
            )
            stats["elasticsearch_docs"] = int(response.json()["count"])
        except Exception as error:
            print(f"warning: elasticsearch stats failed: {error}")
    return stats


def _percentiles(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    def at(ratio: float) -> float:
        return round(ordered[min(len(ordered) - 1, int(len(ordered) * ratio))], 2)
    return {
        "p50_ms": round(statistics.median(ordered), 2),
        "p95_ms": at(0.95),
        "p99_ms": at(0.99),
        "max_ms": round(ordered[-1], 2),
    }


def _assert_p95(label: str, stats: dict) -> None:
    """Make the capacity baseline a gate, not just a printed number."""
    budget = float(os.getenv("IPX_MAX_P95_MS", "5000"))
    p95 = float(stats.get("p95_ms") or 0)
    if p95 > budget:
        raise AssertionError(f"{label} p95 {p95}ms exceeds budget {budget}ms")


def _retrieval_load(tenant_id: str, kb_id: str, requests: int, concurrency: int) -> dict:
    def one(_: int) -> tuple[int, float]:
        db = connect(tenant_id)
        started = time.perf_counter()
        try:
            hits = retrieve(db, tenant_id, kb_id, QUESTION, limit=5)
            return len(hits), (time.perf_counter() - started) * 1000
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        results = list(pool.map(one, range(requests)))
    latencies = [latency for _, latency in results]
    return {
        "requests": len(results),
        "concurrency": concurrency,
        "errors": sum(1 for hits, _ in results if not hits),
        **_percentiles(latencies),
    }


def _http_query_load(client: httpx.Client, headers: dict, kb_id: str, requests: int, concurrency: int) -> dict:
    def one(_: int) -> tuple[int, int, float, str]:
        started = time.perf_counter()
        response = client.post(
            f"{BASE}/api/knowledge-bases/{kb_id}/query",
            headers=headers,
            json={"question": QUESTION, "limit": 5},
            timeout=120.0,
        )
        latency = (time.perf_counter() - started) * 1000
        if response.status_code >= 400:
            return response.status_code, 0, latency, response.text[:120]
        body = response.json()
        return response.status_code, len(body.get("citations") or []), latency, ""

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        results = list(pool.map(one, range(requests)))
    latencies = [latency for _, _, latency, _ in results]
    status_counts: dict[str, int] = {}
    for status, _, _, _ in results:
        status_counts[str(status)] = status_counts.get(str(status), 0) + 1
    return {
        "requests": len(results),
        "concurrency": concurrency,
        "status_counts": status_counts,
        "http_errors": sum(1 for status, _, _, _ in results if status >= 400),
        "empty_citations": sum(1 for status, citations, _, _ in results if status < 400 and not citations),
        "sample_errors": [detail for status, _, _, detail in results if status >= 400][:3],
        **_percentiles(latencies),
    }


def _drop_indexes(client: httpx.Client, tenant_id: str) -> None:
    """删除测试租户在 Qdrant / Elasticsearch 中的残留（DB 删除不会级联到外部索引）。"""
    qdrant = os.getenv("IPX_QDRANT_URL", "").strip()
    collection = os.getenv("IPX_QDRANT_COLLECTION", "ipx_chunks").strip()
    if qdrant:
        try:
            names = client.get(f"{qdrant}/collections", timeout=10).json()["result"]["collections"]
            for item in names:
                name = str(item.get("name", ""))
                if not (name == collection or name.startswith(f"{collection}_")):
                    continue
                client.post(
                    f"{qdrant}/collections/{name}/points/delete",
                    params={"wait": "true"},
                    json={"filter": {"must": [{"key": "tenant_id", "match": {"value": tenant_id}}]}},
                    timeout=30,
                )
        except Exception as error:
            print(f"warning: qdrant cleanup failed: {error}")
    elastic = os.getenv("IPX_ELASTICSEARCH_URL", "").strip()
    index = os.getenv("IPX_ELASTICSEARCH_INDEX", "ipx_chunks").strip()
    if elastic:
        try:
            client.post(
                f"{elastic}/{index}/_delete_by_query",
                params={"refresh": "true", "conflicts": "proceed"},
                json={"query": {"term": {"tenant_id": tenant_id}}},
                timeout=60,
            )
        except Exception as error:
            print(f"warning: elasticsearch cleanup failed: {error}")


def _cleanup_tenant(client: httpx.Client, tenant_id: str) -> None:
    db = connect(tenant_id)
    try:
        rows = db.execute(
            "SELECT c.relname AS table_name FROM pg_class c "
            "JOIN pg_attribute a ON a.attrelid = c.oid "
            "WHERE c.relkind = 'r' AND a.attname = 'tenant_id' AND a.attnum > 0 "
            "AND NOT a.attisdropped AND c.relname <> 'tenants'"
        ).fetchall()
        tables = [row["table_name"] for row in rows]
        for _ in range(len(tables) + 2):
            remaining = 0
            for table in tables:
                try:
                    db.execute("SAVEPOINT cleanup_row")
                    db.execute(f"DELETE FROM {table} WHERE tenant_id=?", (tenant_id,))
                    db.execute("RELEASE SAVEPOINT cleanup_row")
                except Exception:
                    db.execute("ROLLBACK TO SAVEPOINT cleanup_row")
                    remaining += 1
            db.commit()
            if not remaining:
                break
        db.execute("DELETE FROM tenants WHERE id=?", (tenant_id,))
        db.commit()
    finally:
        db.close()
    _drop_indexes(client, tenant_id)


def run(documents: int, requests: int, concurrency: int, keep: bool) -> None:
    suffix = uuid.uuid4().hex[:8]
    email = f"capacity-{suffix}@example.test"
    password = "capacity-password-123456"
    root = DATA_ROOT / f"capacity-{suffix}"

    with httpx.Client(base_url=BASE, timeout=120.0) as client:
        registration = _request(client, "POST", "/api/auth/register", json={
            "tenant_name": f"Capacity {suffix}", "name": "Capacity Admin",
            "email": email, "password": password,
        })
        headers = {"Authorization": f"Bearer {registration['access_token']}"}
        tenant_slug = registration.get("tenant_slug") or ""
        tenant_id = str(registration["user"]["tenant_id"])
        user_id = str(registration["user"]["id"])
        print(f"tenant={tenant_id}")

        kb = _request(client, "POST", "/api/knowledge-bases", headers=headers, json={
            "name": f"Capacity KB {suffix}", "description": "capacity baseline",
        })
        kb_id = str(kb["id"])
        print(f"knowledge_base={kb_id}")

        print(f"writing {documents} documents to {root}")
        _write_documents(root, documents)

        source = _request(client, "POST", "/api/data-sources", headers=headers, json={
            "name": f"Capacity filesystem {suffix}",
            "kind": "filesystem",
            "config": {"root": str(root), "default_users": [user_id]},
            "knowledge_base_id": kb_id,
            "sync_mode": "incremental",
            "schedule": "manual",
        })
        source_id = str(source["id"])

        sync_result: dict = {}

        def sync() -> None:
            try:
                sync_result.update(_request(
                    client, "POST", f"/api/data-sources/{source_id}/sync",
                    headers=headers, timeout=7200.0,
                ))
            except Exception as error:  # 同步失败要在主线程里报出来
                sync_result["error"] = str(error)

        worker = threading.Thread(target=sync)
        started = time.perf_counter()
        baseline = _index_stats(client, tenant_id)
        worker.start()
        db = connect(tenant_id)
        last_printed = 0
        deadline = started + 7200
        try:
            # 同步只负责发现变更并入队；索引由 ingestion-worker 异步完成。
            while True:
                time.sleep(5)
                counts = _document_counts(db, kb_id)
                step = max(1, documents // 10)
                if counts["indexed"] - last_printed >= step or counts["failed"]:
                    print(f"progress indexed={counts['indexed']}/{documents} failed={counts['failed']}")
                    last_printed = counts["indexed"]
                finished = (
                    not worker.is_alive()
                    and counts["total"] > 0
                    and counts["indexed"] + counts["failed"] >= counts["total"]
                )
                if finished:
                    break
                if time.perf_counter() > deadline:
                    raise RuntimeError(f"ingestion did not finish: {counts}")
            worker.join()
            ingest_seconds = time.perf_counter() - started
            counts = _document_counts(db, kb_id)
        finally:
            db.close()

        if sync_result.get("error"):
            raise RuntimeError(f"sync failed: {sync_result['error']}")
        report = sync_result.get("report") or {}
        print(f"sync report={json.dumps(report, ensure_ascii=False)}")
        if counts["failed"]:
            failures = []
            db = connect(tenant_id)
            try:
                failures = [dict(row) for row in db.execute(
                    "SELECT filename,index_error FROM documents WHERE knowledge_base_id=? AND status='failed' LIMIT 5",
                    (kb_id,),
                ).fetchall()]
            finally:
                db.close()
            raise RuntimeError(f"{counts['failed']} documents failed: {failures}")

        db = connect(tenant_id)
        try:
            chunk_row = db.execute(
                "SELECT count(*) AS chunks FROM document_chunks WHERE knowledge_base_id=?", (kb_id,)
            ).fetchone()
            chunks = int(chunk_row["chunks"])
        finally:
            db.close()

        ingest = {
            "documents": counts["total"],
            "indexed": counts["indexed"],
            "seconds": round(ingest_seconds, 2),
            "documents_per_second": round(counts["indexed"] / ingest_seconds, 2) if ingest_seconds else None,
            "chunks": chunks,
        }
        print(f"ingest={json.dumps(ingest)}")
        after = _index_stats(client, tenant_id)
        delta = {
            key: (after[key] - baseline[key]) if isinstance(after[key], int) and isinstance(baseline.get(key), int) else None
            for key in after
        }
        print(f"index_after={json.dumps(after)} index_delta={json.dumps(delta)}")
        print(f"retrieval load: {requests} requests / {concurrency} concurrent")
        retrieval = _retrieval_load(tenant_id, kb_id, requests, concurrency)
        print(f"retrieval={json.dumps(retrieval)}")
        _assert_p95("retrieval", retrieval)

        # 1k 文档的内联索引可能超过 access token 有效期，查询前重新登录。
        session = _request(client, "POST", "/api/auth/login", json={
            "email": email, "password": password, "tenant_slug": tenant_slug,
        })
        headers["Authorization"] = f"Bearer {session['access_token']}"

        print(f"http query load: {requests} requests / {concurrency} concurrent")
        query = _http_query_load(client, headers, kb_id, requests, concurrency)
        print(f"query={json.dumps(query)}")
        _assert_p95("http query", query)

        if not keep:
            _cleanup_tenant(client, tenant_id)
            shutil.rmtree(root, ignore_errors=True)
            print("cleanup: tenant, documents and files removed")
        else:
            print(f"kept: tenant={tenant_id} knowledge_base={kb_id} root={root}")

    print("CAPACITY SMOKE PASSED")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IPX 文档容量基线")
    parser.add_argument("--documents", type=int, default=1000)
    parser.add_argument("--queries", type=int, default=30)
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)
    try:
        run(args.documents, args.queries, args.concurrency, args.keep)
    except Exception as error:
        print(f"CAPACITY SMOKE FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

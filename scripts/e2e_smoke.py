#!/usr/bin/env python3
"""端到端冒烟：Connector → 摄取 → Qdrant → 检索 → 回答。

针对正在运行的 Compose edge（默认 http://127.0.0.1:18000）执行真实 HTTP：
注册租户 → 建知识库 → 在 API 容器数据卷写入文件 → 建 filesystem 数据源 →
同步 → 查询 → 校验引用 → 清理。

用法::

    python3 scripts/e2e_smoke.py
    python3 scripts/e2e_smoke.py --base-url http://127.0.0.1:18000 --keep
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

QUESTION = "员工年假有多少天？"
CONTENT = "# 员工手册\n\n## 年假制度\n\n员工每年享有十五天年假，入职满五年后增加至二十天。\n"


def _api_container() -> str:
    completed = subprocess.run(
        ["docker", "ps", "--filter", "name=ipx-api", "--format", "{{.Names}}"],
        capture_output=True, text=True, check=False,
    )
    names = [name.strip() for name in completed.stdout.splitlines() if name.strip()]
    if not names:
        raise RuntimeError("no running ipx-api container; start compose core first")
    return names[0]


def _write_to_container(container: str, directory: str, content: str) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        local = Path(temporary) / "handbook.md"
        local.write_text(content, encoding="utf-8")
        target = f"{container}:{directory}"
        subprocess.run(["docker", "exec", container, "mkdir", "-p", directory], check=True)
        subprocess.run(["docker", "cp", str(local), f"{target}/handbook.md"], check=True, capture_output=True)
        # docker cp 创建的文件归 root；用 root 调整可读权限，API 进程以 ipx 运行。
        subprocess.run(["docker", "exec", "-u", "root", container, "chmod", "0644", f"{directory}/handbook.md"], check=True)


def _request(client: httpx.Client, method: str, path: str, **kwargs) -> dict:
    response = client.request(method, path, **kwargs)
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {path} → HTTP {response.status_code}: {response.text[:500]}")
    return response.json() if response.content else {}


def _wait_indexed(client: httpx.Client, headers: dict, kb_id: str, filename: str, timeout: float = 180.0) -> dict:
    """同步只负责入队，索引由 ingestion-worker 异步完成，查询前必须等它落库。"""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        documents = _request(client, "GET", f"/api/knowledge-bases/{kb_id}/documents", headers=headers)
        last = next((item for item in documents if item.get("filename") == filename), None)
        if last and last.get("status") == "indexed":
            return last
        if last and last.get("status") == "failed":
            raise RuntimeError(f"{filename} indexing failed: {last.get('index_error')}")
        time.sleep(1.0)
    raise RuntimeError(f"{filename} did not finish indexing within {timeout}s: {last}")


def _load(client: httpx.Client, headers: dict, kb_id: str, requests: int, concurrency: int) -> dict:
    """Small closed-loop load: enough to catch connection/pool regressions."""
    def one(_: int) -> tuple[int, float]:
        started = time.perf_counter()
        response = client.post(
            f"/api/knowledge-bases/{kb_id}/query",
            headers=headers,
            json={"question": QUESTION, "limit": 5},
        )
        return response.status_code, (time.perf_counter() - started) * 1000

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        results = list(pool.map(one, range(max(1, requests))))
    latencies = sorted(latency for _, latency in results)
    errors = sum(1 for status, _ in results if status >= 400)
    return {
        "requests": len(results),
        "concurrency": concurrency,
        "errors": errors,
        "p50_ms": round(statistics.median(latencies), 2),
        "p95_ms": round(latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))], 2),
        "max_ms": round(latencies[-1], 2),
    }


def _assert_p95(metrics: dict) -> None:
    budget = float(os.getenv("IPX_MAX_P95_MS", "5000"))
    p95 = float(metrics.get("p95_ms") or 0)
    if p95 > budget:
        raise AssertionError(f"load p95 {p95}ms exceeds budget {budget}ms")


def _qdrant_container() -> str:
    completed = subprocess.run(
        ["docker", "ps", "--filter", "name=qdrant", "--format", "{{.Names}}"],
        capture_output=True, text=True, check=False,
    )
    names = [name.strip() for name in completed.stdout.splitlines() if name.strip()]
    if not names:
        raise RuntimeError("no running qdrant container; cannot run fault injection")
    return names[0]


def _wait_qdrant(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(url, timeout=2.0).status_code < 500:
                return
        except Exception:
            pass
        time.sleep(1.0)
    raise RuntimeError(f"qdrant did not become healthy: {url}")


def run(base_url: str, keep: bool, load: int, concurrency: int, fault_qdrant: bool) -> None:
    container = _api_container()
    suffix = uuid.uuid4().hex[:8]
    email = f"e2e-{suffix}@example.test"
    password = "e2e-password-123456"
    tenant_name = f"E2E {suffix}"
    remote_dir = f"/app/data/e2e-{suffix}"

    with httpx.Client(base_url=base_url, timeout=120.0) as client:
        print(f"API: {base_url}  container: {container}")
        registration = _request(client, "POST", "/api/auth/register", json={
            "tenant_name": tenant_name, "name": "E2E Admin", "email": email, "password": password,
        })
        token = registration.get("access_token")
        user_id = (registration.get("user") or {}).get("id")
        if not token or not user_id:
            raise RuntimeError(f"registration did not return token/user: {registration}")
        headers = {"Authorization": f"Bearer {token}"}
        print(f"tenant={registration.get('tenant_slug')} user={user_id}")

        knowledge_base = _request(client, "POST", "/api/knowledge-bases", headers=headers, json={
            "name": f"E2E KB {suffix}", "description": "connector e2e",
        })
        kb_id = knowledge_base.get("id") or knowledge_base.get("knowledge_base", {}).get("id")
        if not kb_id:
            raise RuntimeError(f"knowledge base creation returned no id: {knowledge_base}")
        print(f"knowledge_base={kb_id}")

        _write_to_container(container, remote_dir, CONTENT)
        source = _request(client, "POST", "/api/data-sources", headers=headers, json={
            "name": f"E2E filesystem {suffix}",
            "kind": "filesystem",
            "config": {"root": remote_dir, "default_users": [user_id]},
            "knowledge_base_id": kb_id,
            "sync_mode": "incremental",
            "schedule": "manual",
        })
        source_id = source["id"]
        print(f"data_source={source_id}")

        sync = _request(client, "POST", f"/api/data-sources/{source_id}/sync", headers=headers)
        report = sync.get("report") or {}
        print(f"sync status={sync.get('status')} report={json.dumps(report, ensure_ascii=False)}")
        if report.get("failed") or not report.get("added"):
            raise RuntimeError(f"sync did not add the document: {sync}")

        indexed = _wait_indexed(client, headers, kb_id, "handbook.md")
        print(f"index status={indexed['status']} chunks={indexed.get('chunk_count')}")

        answer = _request(client, "POST", f"/api/knowledge-bases/{kb_id}/query", headers=headers, json={
            "question": QUESTION, "limit": 5,
        })
        citations = answer.get("citations") or []
        print(f"answer mode={answer.get('mode')} citations={len(citations)}")
        print(f"citation_documents={[str(item.get('document_id')) for item in citations]}")
        print(f"answer preview={str(answer.get('answer', ''))[:160]}")
        if not citations:
            raise RuntimeError("query returned no citations; ingestion or retrieval failed")
        if not any(str(item.get("filename")) == "handbook.md" for item in citations):
            raise RuntimeError(f"handbook.md not cited: {citations}")

        records = _request(client, "GET", f"/api/data-sources/{source_id}/records", headers=headers)
        if not records or records[0].get("external_id") != "handbook.md":
            raise RuntimeError(f"record mapping is wrong: {records}")
        print(f"records={len(records)} acl={records[0].get('acl')}")

        if load:
            metrics = _load(client, headers, kb_id, load, concurrency)
            print(f"load={json.dumps(metrics)}")
            if metrics["errors"]:
                raise RuntimeError(f"load produced {metrics['errors']} errors")
            _assert_p95(metrics)

        if fault_qdrant:
            qdrant = _qdrant_container()
            print(f"fault injection: stopping {qdrant}")
            subprocess.run(["docker", "stop", qdrant], check=True, capture_output=True)
            try:
                fallback = _request(client, "POST", f"/api/knowledge-bases/{kb_id}/query", headers=headers, json={
                    "question": QUESTION, "limit": 5,
                })
                fallback_citations = fallback.get("citations") or []
                print(f"qdrant down: mode={fallback.get('mode')} citations={len(fallback_citations)}")
                if not fallback_citations:
                    raise RuntimeError("Qdrant outage did not degrade to lexical/local retrieval")
            finally:
                subprocess.run(["docker", "start", qdrant], check=False, capture_output=True)
                _wait_qdrant("http://127.0.0.1:6333/healthz")
                print(f"fault injection: {qdrant} restored")

        if not keep:
            for item in citations:
                document_id = item.get("document_id")
                if document_id:
                    response = client.delete(f"/api/documents/{document_id}", headers=headers)
                    if response.status_code >= 400:
                        print(f"warning: document cleanup failed: {response.status_code}")
            _request(client, "DELETE", f"/api/data-sources/{source_id}", headers=headers)
            subprocess.run(
                ["docker", "exec", "-u", "root", container, "rm", "-rf", remote_dir],
                check=False, capture_output=True,
            )
            print("cleanup: data source and documents removed")
        else:
            print(f"kept: data_source={source_id} knowledge_base={kb_id}")

    print("E2E SMOKE PASSED")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IPX connector → retrieval 端到端冒烟")
    parser.add_argument("--base-url", default="http://127.0.0.1:18000")
    parser.add_argument("--keep", action="store_true", help="保留测试数据")
    parser.add_argument("--load", type=int, default=0, help="同步完成后额外发起 N 次查询")
    parser.add_argument("--concurrency", type=int, default=4, help="负载并发数")
    parser.add_argument("--fault-qdrant", action="store_true", help="停止 Qdrant 验证检索降级，然后恢复")
    args = parser.parse_args(argv)
    try:
        run(args.base_url.rstrip("/"), args.keep, args.load, args.concurrency, args.fault_qdrant)
    except Exception as error:
        print(f"E2E SMOKE FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

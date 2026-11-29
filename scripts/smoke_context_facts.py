#!/usr/bin/env python3
"""IPX Context 时序事实冒烟：摄取 → 抽取 → 取代 → as_of → 问答注入 → ACL。

针对运行中的 Compose edge 执行真实 HTTP，并在 API 容器数据卷写入两篇文档：

    python3 scripts/smoke_context_facts.py
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx

QUESTION = "谁负责 IPX 项目？"
OLD = "# 项目分工\n\n张三负责 IPX 项目，自 2025 年 1 月起。\n"
NEW = "# 项目分工\n\n李四负责 IPX 项目，自 2026 年 3 月起。\n"


def _container() -> str:
    completed = subprocess.run(
        ["docker", "ps", "--filter", "name=ipx-api", "--format", "{{.Names}}"],
        capture_output=True, text=True, check=False,
    )
    names = [name.strip() for name in completed.stdout.splitlines() if name.strip()]
    if not names:
        raise RuntimeError("no running ipx-api container")
    return names[0]


def _write(container: str, directory: str, files: dict[str, str]) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        local = Path(temporary)
        for name, content in files.items():
            (local / name).write_text(content, encoding="utf-8")
        subprocess.run(["docker", "exec", container, "mkdir", "-p", directory], check=True)
        subprocess.run(["docker", "cp", f"{local}/.", f"{container}:{directory}"], check=True, capture_output=True)
        subprocess.run(
            ["docker", "exec", "-u", "root", container, "chmod", "-R", "a+rX", directory],
            check=True,
        )


def _request(client: httpx.Client, method: str, path: str, **kwargs) -> dict | list:
    response = client.request(method, path, **kwargs)
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {path} → HTTP {response.status_code}: {response.text[:300]}")
    return response.json() if response.content else {}


def _wait_indexed(client: httpx.Client, headers: dict, kb_id: str, names: set[str], timeout: float = 180.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        documents = _request(client, "GET", f"/api/knowledge-bases/{kb_id}/documents", headers=headers)
        status = {item["filename"]: item["status"] for item in documents if item["filename"] in names}
        if status and all(value == "indexed" for value in status.values()):
            return
        if any(value == "failed" for value in status.values()):
            raise RuntimeError(f"indexing failed: {status}")
        time.sleep(1.0)
    raise RuntimeError(f"documents not indexed: {names}")


def run(base_url: str, keep: bool) -> None:
    container = _container()
    suffix = uuid.uuid4().hex[:8]
    directory = f"/app/data/context-{suffix}"
    with httpx.Client(base_url=base_url, timeout=120.0) as client:
        registration = _request(client, "POST", "/api/auth/register", json={
            "tenant_name": f"Context {suffix}", "name": "Context Admin",
            "email": f"context-{suffix}@example.test", "password": "context-password-123456",
        })
        headers = {"Authorization": f"Bearer {registration['access_token']}"}
        user_id = str(registration["user"]["id"])
        kb = _request(client, "POST", "/api/knowledge-bases", headers=headers, json={
            "name": f"Context KB {suffix}", "description": "temporal facts",
        })
        kb_id = str(kb["id"])

        _write(container, directory, {"old.md": OLD, "new.md": NEW})
        source = _request(client, "POST", "/api/data-sources", headers=headers, json={
            "name": f"Context filesystem {suffix}", "kind": "filesystem",
            "config": {"root": directory, "default_users": [user_id]},
            "knowledge_base_id": kb_id, "sync_mode": "incremental", "schedule": "manual",
        })
        source_id = str(source["id"])
        sync = _request(client, "POST", f"/api/data-sources/{source_id}/sync", headers=headers)
        print(f"sync added={(sync.get('report') or {}).get('added')}")
        _wait_indexed(client, headers, kb_id, {"old.md", "new.md"})
        print("indexed old.md + new.md")

        current = _request(client, "GET", "/api/context/facts", headers=headers, params={"entity": "IPX 项目"})
        subjects = [item["subject"] for item in current]
        print(f"current facts: {json.dumps(subjects, ensure_ascii=False)}")
        if subjects != ["李四"]:
            raise RuntimeError(f"expected only 李四 as current owner, got {subjects}")
        evidence = current[0].get("evidence") or []
        if not any(item["filename"] == "new.md" for item in evidence):
            raise RuntimeError(f"evidence missing new.md: {evidence}")

        historical = _request(
            client, "GET", "/api/context/facts", headers=headers,
            params={"entity": "IPX 项目", "as_of": "2025-06-01"},
        )
        old_subjects = [item["subject"] for item in historical]
        print(f"as_of 2025-06 facts: {json.dumps(old_subjects, ensure_ascii=False)}")
        if old_subjects != ["张三"]:
            raise RuntimeError(f"as_of query should return 张三, got {old_subjects}")

        answer = _request(client, "POST", f"/api/knowledge-bases/{kb_id}/query", headers=headers, json={
            "question": QUESTION, "limit": 5,
        })
        print(f"answer mode={answer.get('mode')} citations={len(answer.get('citations') or [])}")
        print(f"answer preview={str(answer.get('answer', ''))[:200]}")
        if "李四" not in str(answer.get("answer", "")):
            raise RuntimeError(f"answer did not use the current fact: {answer.get('answer')!r}")

        # 别名：把 "IPX" 登记为 "IPX 项目" 的别名，问题里的简称也要命中同一实体。
        entities = _request(client, "GET", "/api/context/entities", headers=headers, params={"q": "IPX 项目"})
        target = next(item["id"] for item in entities if item["name"] == "IPX 项目")
        _request(client, "POST", f"/api/context/entities/{target}/aliases", headers=headers, json={"alias": "IPX"})
        alias_answer = _request(client, "POST", f"/api/knowledge-bases/{kb_id}/query", headers=headers, json={
            "question": "谁负责 IPX？", "limit": 5,
        })
        print(f"alias answer preview={str(alias_answer.get('answer', ''))[:160]}")
        if "李四" not in str(alias_answer.get("answer", "")):
            raise RuntimeError(f"alias question did not resolve to the canonical fact: {alias_answer.get('answer')!r}")

        # ACL 负例：把新文档只授权给一个无关用户，事实必须立即从所有者视图消失。
        documents = _request(client, "GET", f"/api/knowledge-bases/{kb_id}/documents", headers=headers)
        new_doc = next(item["id"] for item in documents if item["filename"] == "new.md")
        _request(client, "PUT", f"/api/documents/{new_doc}/acl", headers=headers, json={
            "entries": [{"subject_type": "user", "subject_id": str(uuid.uuid4()), "permission": "read"}],
        })
        hidden = _request(client, "GET", "/api/context/facts", headers=headers, params={"entity": "IPX 项目"})
        print(f"owner view after ACL change: {json.dumps([item['subject'] for item in hidden], ensure_ascii=False)}")
        if any(item["subject"] == "李四" for item in hidden):
            raise RuntimeError("fact leaked after evidence ACL was restricted")

        if not keep:
            for item in documents:
                client.delete(f"/api/documents/{item['id']}", headers=headers)
            _request(client, "DELETE", f"/api/data-sources/{source_id}", headers=headers)
            subprocess.run(
                ["docker", "exec", "-u", "root", container, "rm", "-rf", directory],
                check=False, capture_output=True,
            )
            print("cleanup: documents, data source and files removed")
        else:
            print(f"kept: knowledge_base={kb_id} directory={directory}")
    print("CONTEXT FACTS SMOKE PASSED")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IPX Context 时序事实冒烟")
    parser.add_argument("--base-url", default="http://127.0.0.1:18000")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)
    try:
        run(args.base_url.rstrip("/"), args.keep)
    except Exception as error:
        print(f"CONTEXT FACTS SMOKE FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

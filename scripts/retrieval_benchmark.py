#!/usr/bin/env python3
"""检索 A/B 对照脚本（Haystack 生态的离线基线）。

平台运行时**不依赖 Haystack**：这里只提供一个可重复的评测夹具，把当前
``retrieval.search``（整文档 BM25 + 字符相似度）与分块 ``bm25_rank`` 放在
同一数据集上对比。若要接入 Haystack，只需把它的 retriever 结果适配成
``[{"document_id": ...}]`` 形态，复用 ``evaluate()``。

用法::

    python3 scripts/retrieval_benchmark.py
    python3 scripts/retrieval_benchmark.py --dataset eval.json --k 5 --json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.api.retrieval import bm25_rank, search, split_chunks_with_offsets  # noqa: E402

BUILTIN_DATASET: dict[str, Any] = {
    "documents": [
        {
            "id": "doc-holiday",
            "filename": "员工手册.md",
            "content": "员工年假为每年十五天。入职满五年后增加至二十天，需提前三个工作日申请。",
        },
        {
            "id": "doc-travel",
            "filename": "差旅制度.md",
            "content": "出差住宿标准：一线城市每晚不超过六百元，其他城市不超过四百元。",
        },
        {
            "id": "doc-reimburse",
            "filename": "报销流程.md",
            "content": "报销需在费用发生后三十天内提交，附发票与审批单，超过期限需财务总监审批。",
        },
    ],
    "queries": [
        {"question": "年假有几天", "relevant": ["doc-holiday"]},
        {"question": "出差住宿标准是多少", "relevant": ["doc-travel"]},
        {"question": "报销期限多久", "relevant": ["doc-reimburse"]},
        {"question": "入职五年后年假多少天", "relevant": ["doc-holiday"]},
    ],
}

Retriever = Callable[[str, int], list[dict]]


def load_dataset(path: str | None = None) -> dict[str, Any]:
    """读取 JSON 或 JSONL 数据集；未提供时返回内置样例。"""
    if not path:
        return BUILTIN_DATASET
    body = Path(path).read_text(encoding="utf-8")
    if path.endswith(".json"):
        data = json.loads(body)
        return {"documents": data.get("documents", []), "queries": data.get("queries", [])}
    documents: list[dict] = []
    queries: list[dict] = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        item = json.loads(line)
        documents.extend(item.get("documents") or [])
        if item.get("question"):
            queries.append({"question": item["question"], "relevant": item.get("relevant") or []})
    return {"documents": documents, "queries": queries}


def build_chunks(documents: list[dict]) -> list[dict]:
    chunks: list[dict] = []
    for document in documents:
        for index, (start, end, text) in enumerate(split_chunks_with_offsets(str(document.get("content") or ""))):
            chunks.append({
                "document_id": document["id"],
                "filename": document.get("filename", ""),
                "version": int(document.get("version") or 1),
                "chunk_index": index,
                "text": text,
                "start_offset": start,
                "end_offset": end,
                "page_start": None,
                "page_end": None,
            })
    return chunks


def evaluate(retriever: Retriever, dataset: dict[str, Any], k: int = 5) -> dict[str, Any]:
    """计算 Recall@k、MRR 与 p50 延迟；无相关问题按 0 计。"""
    recalls: list[float] = []
    reciprocal_ranks: list[float] = []
    latencies: list[float] = []
    for query in dataset.get("queries", []):
        relevant = {str(item) for item in query.get("relevant") or []}
        started = time.perf_counter()
        hits = retriever(query["question"], k)
        latencies.append((time.perf_counter() - started) * 1000)
        ids = [str(hit.get("document_id", "")) for hit in hits[:k]]
        if not relevant:
            recalls.append(0.0)
            reciprocal_ranks.append(0.0)
            continue
        recalls.append(len(relevant & set(ids)) / len(relevant))
        rank = next((index for index, item in enumerate(ids, start=1) if item in relevant), None)
        reciprocal_ranks.append(1.0 / rank if rank else 0.0)
    return {
        "queries": len(dataset.get("queries", [])),
        "recall_at_k": round(sum(recalls) / len(recalls), 4) if recalls else 0.0,
        "mrr": round(sum(reciprocal_ranks) / len(reciprocal_ranks), 4) if reciprocal_ranks else 0.0,
        "p50_ms": round(statistics.median(latencies), 2) if latencies else 0.0,
    }


def benchmark(dataset: dict[str, Any], k: int = 5) -> dict[str, Any]:
    documents = dataset.get("documents", [])
    chunks = build_chunks(documents)
    return {
        "legacy_search": evaluate(lambda q, limit: search(q, documents, limit=limit), dataset, k),
        "chunk_bm25": evaluate(lambda q, limit: bm25_rank(q, chunks, limit=limit), dataset, k),
    }


def _print_table(results: dict[str, Any], k: int) -> None:
    print(f"检索 A/B 对照（k={k}）")
    print(f"{'strategy':<16}{'queries':>8}{'recall@k':>10}{'mrr':>8}{'p50_ms':>10}")
    for name, metrics in results.items():
        print(f"{name:<16}{metrics['queries']:>8}{metrics['recall_at_k']:>10.4f}{metrics['mrr']:>8.4f}{metrics['p50_ms']:>10.2f}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="对比整文档 BM25 与分块 BM25 的检索效果")
    parser.add_argument("--dataset", help="JSON 或 JSONL 评测集；缺省使用内置样例")
    parser.add_argument("--k", type=int, default=5, help="返回片段数（默认 5）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出，便于 CI 采集")
    args = parser.parse_args(argv)

    dataset = load_dataset(args.dataset)
    results = benchmark(dataset, args.k)
    if args.json:
        print(json.dumps({"k": args.k, "results": results}, ensure_ascii=False, indent=2))
    else:
        _print_table(results, args.k)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

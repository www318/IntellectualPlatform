#!/usr/bin/env python3
"""记忆检索 golden 评测：对 hybrid_rank_memories 度量 Recall@k 与 MRR。

    python3 scripts/evaluate_memory_retrieval.py
    python3 scripts/evaluate_memory_retrieval.py --k 3 --json

评测不连数据库与 Qdrant：记忆行直接来自 golden 集，向量打分用默认
embedder（离线 hash 或 IPX_EMBEDDING_* 配置的真实 embedding）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.api.memory_retrieval import hybrid_rank_memories  # noqa: E402

# evaluation/ 是结构化 golden 集与评测器；evals/ 只保留 chat 质量历史结果。
DEFAULT = ROOT / "evaluation/memory_retrieval/golden.json"


def load_cases(path: str) -> list[dict]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return list(payload.get("cases") or [])


def evaluate(cases: list[dict], k: int = 5) -> dict:
    total = 0
    recall_hits = 0
    reciprocal_sum = 0.0
    per_case = []
    for case in cases:
        expected = list(case.get("expected_ids") or [])
        ranked = hybrid_rank_memories(list(case["memories"]), case["query"], limit=k)
        ranked_ids = [str(item.get("id")) for item in ranked]
        hits = [memory_id for memory_id in expected if memory_id in ranked_ids]
        total += len(expected)
        recall_hits += len(hits)
        first_rank = next(
            (ranked_ids.index(memory_id) + 1 for memory_id in expected if memory_id in ranked_ids),
            None,
        )
        reciprocal_sum += 1.0 / first_rank if first_rank else 0.0
        per_case.append({
            "id": case["id"],
            "expected": expected,
            "ranked": ranked_ids,
            "hits": len(hits),
            "first_rank": first_rank,
        })
    return {
        "cases": per_case,
        "queries": len(cases),
        "recall_at_k": round(recall_hits / total, 4) if total else 0.0,
        "mrr": round(reciprocal_sum / len(cases), 4) if cases else 0.0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IPX 记忆检索 golden 评测")
    parser.add_argument("--cases", default=str(DEFAULT))
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    summary = evaluate(load_cases(args.cases), k=args.k)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for case in summary["cases"]:
            mark = "PASS" if case["hits"] == len(case["expected"]) else "MISS"
            print(f"[{mark}] {case['id']}  hits={case['hits']}/{len(case['expected'])} first_rank={case['first_rank']}")
        print(f"\nrecall@{args.k}={summary['recall_at_k']} mrr={summary['mrr']} queries={summary['queries']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

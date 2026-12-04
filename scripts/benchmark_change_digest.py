"""AI Change Digest 聚合层基准：覆盖率合并与成本预估在大规模变更集上的耗时。

只测纯 Python 路径，不调用模型、不访问数据库。用法：

    python scripts/benchmark_change_digest.py --files 800 --batches 12 --runs 20

输出中的 p50/p95 用于发现聚合层的线性退化；阈值由使用方按机器自行设定。
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.api.routers.change_reviews import build_coverage, estimate_cost  # noqa: E402


class _NoPriceDB:
    def execute(self, *args, **kwargs):
        class _Empty:
            def fetchone(self):
                return None

        return _Empty()


def _fixture(files: int, batches: int):
    paths = [f"packages/pkg{index % 12}/src/module{index}.ts" for index in range(files)]
    digest = {
        "files": [
            {"path": path, "additions": index % 40, "deletions": index % 9, "diff": "-old\n+new"}
            for index, path in enumerate(paths)
        ],
        "batches": [
            {"index": index + 1, "files": paths[index::batches]}
            for index in range(batches)
        ],
        "batchCount": batches,
    }
    reviews = []
    for batch in range(batches):
        batch_paths = paths[batch::batches]
        reviews.append(
            {
                "batchIndex": batch + 1,
                "status": "ok",
                "result": {
                    "groups": [
                        {
                            "title": f"分组 {batch}",
                            "summary": "",
                            "files": batch_paths[: max(1, len(batch_paths) // 2)],
                        }
                    ],
                    "ungrouped": batch_paths[max(1, len(batch_paths) // 2) :],
                },
            }
        )
    return digest, reviews


def _percentile(values: list[float], ratio: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(len(ordered) * ratio)))
    return ordered[index] * 1000


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=800)
    parser.add_argument("--batches", type=int, default=12)
    parser.add_argument("--runs", type=int, default=20)
    args = parser.parse_args()

    digest, reviews = _fixture(args.files, args.batches)
    db = _NoPriceDB()
    coverage_times: list[float] = []
    cost_times: list[float] = []
    coverage = {}
    for _ in range(max(1, args.runs)):
        started = time.perf_counter()
        coverage = build_coverage(digest, reviews)
        coverage_times.append(time.perf_counter() - started)
        started = time.perf_counter()
        estimate_cost(db, "tenant", "unknown", "unknown-model", 30_000)
        cost_times.append(time.perf_counter() - started)

    print(f"synthetic files={args.files} batches={args.batches} runs={args.runs}")
    print(
        f"coverage  p50={_percentile(coverage_times, 0.5):.3f}ms "
        f"p95={_percentile(coverage_times, 0.95):.3f}ms "
        f"mean={statistics.mean(coverage_times) * 1000:.3f}ms"
    )
    print(
        f"estimate  p50={_percentile(cost_times, 0.5):.3f}ms "
        f"p95={_percentile(cost_times, 0.95):.3f}ms "
        f"mean={statistics.mean(cost_times) * 1000:.3f}ms"
    )
    print(
        f"result    covered={coverage['coveredFiles']}/{coverage['totalFiles']} "
        f"percent={coverage['percent']} batches={coverage['completedBatches']}"
    )


if __name__ == "__main__":
    main()

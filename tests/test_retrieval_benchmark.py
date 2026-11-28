"""检索 A/B 脚本：指标计算与内置数据集。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("retrieval_benchmark", ROOT / "scripts/retrieval_benchmark.py")
benchmark = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(benchmark)


def test_perfect_retriever_scores_one():
    dataset = {"documents": [], "queries": [{"question": "q", "relevant": ["d1"]}]}
    metrics = benchmark.evaluate(lambda question, k: [{"document_id": "d1"}], dataset, 5)
    assert metrics == {"queries": 1, "recall_at_k": 1.0, "mrr": 1.0, "p50_ms": metrics["p50_ms"]}


def test_missing_hits_score_zero():
    dataset = {"documents": [], "queries": [{"question": "q", "relevant": ["d1"]}]}
    metrics = benchmark.evaluate(lambda question, k: [], dataset, 5)
    assert metrics["recall_at_k"] == 0.0
    assert metrics["mrr"] == 0.0


def test_mrr_uses_the_first_relevant_rank():
    dataset = {"documents": [], "queries": [{"question": "q", "relevant": ["d2"]}]}
    hits = [{"document_id": "d1"}, {"document_id": "d2"}]
    assert benchmark.evaluate(lambda question, k: hits, dataset, 5)["mrr"] == 0.5


def test_builtin_dataset_runs_both_strategies():
    results = benchmark.benchmark(benchmark.BUILTIN_DATASET, k=3)
    assert set(results) == {"legacy_search", "chunk_bm25"}
    assert all(item["queries"] == 4 for item in results.values())
    assert results["chunk_bm25"]["recall_at_k"] > 0


def test_json_output_is_machine_readable(capsys):
    assert benchmark.main(["--json", "--k", "3"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["k"] == 3
    assert "chunk_bm25" in payload["results"]

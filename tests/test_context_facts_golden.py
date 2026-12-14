"""规则抽取 golden 集：必需用例与禁止项必须通过。

已知缺口（“接替…负责”“加入公司，负责…”）标记为 required=false，
作为是否引入 LLM 抽取的评估依据。
"""
from __future__ import annotations

from pathlib import Path

from packages.fact_extraction.evaluation import evaluate, load_cases

GOLDEN = Path(__file__).resolve().parents[1] / "evaluation/context_facts/golden.json"


def test_golden_fact_set_keeps_precision_and_required_cases():
    summary = evaluate(load_cases(GOLDEN))

    assert summary["required_failures"] == []
    assert summary["forbidden_hits"] == 0
    assert summary["precision"] >= 0.99
    # 当前规则版的召回基线；提升它需要共指/事件理解，而不是放宽规则。
    assert summary["recall"] >= 0.7
    assert {case["name"] for case in summary["cases"] if not case["passed"]} <= {
        "handover-coreference", "joined-then-responsible",
    }

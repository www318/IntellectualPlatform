"""B3-05-10：Golden Dataset 评测验收。

核心指标 FalseValidationRate 必须为 0——错误结论绝不能被错误晋升。
"""
from __future__ import annotations

from evaluation.change_review.validator.evaluate import evaluate, load_dataset


def test_golden_dataset_covers_all_groups():
    cases = load_dataset()
    assert len(cases) == 16
    groups = {case["group"] for case in cases}
    assert groups == {"valid_evidence", "invalid_evidence", "duplicate_findings",
                      "severity_conflicts", "human_decisions"}


def test_golden_evaluation_metrics():
    report = evaluate()
    # 核心：错误晋升率必须为 0（安全类 Finding 误晋升是最大风险）。
    assert report["falseValidationRate"] == 0.0
    assert report["falseRejectionRate"] == 0.0
    assert report["accuracy"] == 1.0
    assert report["evidencePrecision"] == 1.0
    assert report["evidenceRecall"] == 1.0
    assert 0 < report["humanEscalationRate"] < 0.5  # 有人工但不过度
    assert report["idempotencyRate"] == 1.0


def test_attack_cases_all_rejected_or_escalated():
    report = evaluate()
    for row in report["rows"]:
        if row["group"] == "invalid_evidence":
            assert row["predicted"] in ("REJECTED", "NEEDS_HUMAN"), row["id"]
            assert row["predicted"] != "VALIDATED", row["id"]

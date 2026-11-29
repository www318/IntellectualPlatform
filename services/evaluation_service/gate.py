"""IPX Eval 回归门禁（文档 §12.2）。

评估不是为了出一张好看的报表，而是为了在模型、Prompt、分块策略变化后
阻止质量回退。因此这里同时提供两件事：

* 绝对阈值：低于底线直接失败；
* 相对回归：与基线相比下降超过容差即失败，哪怕仍然高于底线。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

from packages.observability_core import (
    faithfulness,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)

DEFAULT_THRESHOLDS: dict[str, float] = {
    "recall": 0.80,
    "precision": 0.60,
    "mrr": 0.70,
    "ndcg": 0.70,
    "faithfulness": 0.90,
    "tool_accuracy": 0.95,
}


class RegressionError(RuntimeError):
    def __init__(self, message: str, regressions: Mapping[str, float]) -> None:
        super().__init__(message)
        self.regressions = dict(regressions)


@dataclass(frozen=True, slots=True)
class EvalSample:
    sample_id: str
    retrieved: tuple[str, ...] = ()
    relevant: tuple[str, ...] = ()
    claims_supported: tuple[bool, ...] = ()
    expected_tool: str = ""
    actual_tool: str = ""
    latency_ms: float = 0.0

    def __post_init__(self) -> None:
        if not self.sample_id:
            raise ValueError("sample requires an id")
        if self.latency_ms < 0:
            raise ValueError("latency cannot be negative")


@dataclass(frozen=True, slots=True)
class EvalReport:
    metrics: Mapping[str, float]
    sample_count: int
    failures: tuple[str, ...] = ()
    passed: bool = True

    def to_dict(self) -> dict:
        return {"metrics": dict(self.metrics), "sample_count": self.sample_count,
                "failures": list(self.failures), "passed": self.passed}


class EvaluationService:
    def __init__(self, thresholds: Mapping[str, float] | None = None, *, k: int = 5,
                 regression_tolerance: float = 0.02) -> None:
        if k < 1:
            raise ValueError("k must be >= 1")
        if regression_tolerance < 0:
            raise ValueError("regression_tolerance cannot be negative")
        self.thresholds = dict(DEFAULT_THRESHOLDS if thresholds is None else thresholds)
        self.k = k
        self.regression_tolerance = regression_tolerance

    def evaluate(self, samples: Sequence[EvalSample]) -> EvalReport:
        if not samples:
            raise ValueError("at least one sample is required")

        recall = _mean(recall_at_k(sample.retrieved, sample.relevant, self.k) for sample in samples)
        precision = _mean(precision_at_k(sample.retrieved, sample.relevant, self.k) for sample in samples)
        mrr = _mean(reciprocal_rank(sample.retrieved, sample.relevant) for sample in samples)
        ndcg = _mean(ndcg_at_k(sample.retrieved, sample.relevant, self.k) for sample in samples)
        claim_scores = [faithfulness(sample.claims_supported) for sample in samples if sample.claims_supported]
        tool_samples = [sample for sample in samples if sample.expected_tool]
        tool_accuracy = (_mean(1.0 if sample.actual_tool == sample.expected_tool else 0.0
                               for sample in tool_samples) if tool_samples else 1.0)

        metrics = {
            "recall": round(recall, 4),
            "precision": round(precision, 4),
            "mrr": round(mrr, 4),
            "ndcg": round(ndcg, 4),
            "faithfulness": round(_mean(claim_scores), 4),
            "tool_accuracy": round(tool_accuracy, 4),
            "latency_p95_ms": round(_p95([sample.latency_ms for sample in samples]), 3),
        }
        failures = tuple(
            f"{name}={metrics[name]:.4f} < threshold {threshold:.4f}"
            for name, threshold in self.thresholds.items()
            if name in metrics and metrics[name] < threshold
        )
        return EvalReport(metrics=metrics, sample_count=len(samples), failures=failures,
                          passed=not failures)

    def gate(self, report: EvalReport) -> EvalReport:
        if not report.passed:
            raise RegressionError("evaluation below absolute thresholds", {"thresholds": 1.0})
        return report

    def compare(self, baseline: EvalReport, candidate: EvalReport,
                *, tolerance: float | None = None) -> dict[str, float]:
        """返回各指标变化量；任何下降超过容差都视为回归。"""
        allowed = self.regression_tolerance if tolerance is None else tolerance
        deltas: dict[str, float] = {}
        regressions: dict[str, float] = {}
        for name, before in baseline.metrics.items():
            if name not in candidate.metrics or name == "latency_p95_ms":
                continue
            delta = round(candidate.metrics[name] - before, 4)
            deltas[name] = delta
            if delta < -allowed:
                regressions[name] = delta
        if regressions:
            raise RegressionError(
                "quality regressed beyond tolerance: "
                + ", ".join(f"{name} {delta:+.4f}" for name, delta in sorted(regressions.items())),
                regressions,
            )
        return deltas


def _mean(values: Iterable[float]) -> float:
    items = list(values)
    return sum(items) / len(items) if items else 0.0


def _p95(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[index]

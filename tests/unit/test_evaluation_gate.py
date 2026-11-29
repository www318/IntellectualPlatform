from __future__ import annotations

import pytest

from services.evaluation_service import EvalReport, EvalSample, EvaluationService, RegressionError


def sample(sample_id: str, *, retrieved=("a",), relevant=("a",), claims=(True,),
           expected_tool: str = "knowledge_search", actual_tool: str = "knowledge_search",
           latency_ms: float = 100.0) -> EvalSample:
    return EvalSample(sample_id=sample_id, retrieved=retrieved, relevant=relevant,
                      claims_supported=claims, expected_tool=expected_tool,
                      actual_tool=actual_tool, latency_ms=latency_ms)


def test_perfect_samples_pass_every_threshold():
    report = EvaluationService().evaluate([sample("s1"), sample("s2")])
    assert report.passed and report.failures == ()
    assert report.metrics["recall"] == 1.0
    assert report.metrics["faithfulness"] == 1.0
    assert report.metrics["tool_accuracy"] == 1.0


def test_low_quality_fails_the_gate_with_actionable_failures():
    service = EvaluationService()
    report = service.evaluate([sample("s1", retrieved=("z",), claims=(False,)),
                               sample("s2", retrieved=("z",), claims=(False,))])
    assert not report.passed
    assert any("recall" in failure for failure in report.failures)
    assert any("faithfulness" in failure for failure in report.failures)
    with pytest.raises(RegressionError, match="absolute thresholds"):
        service.gate(report)


def test_tool_accuracy_only_counts_samples_with_expected_tools():
    service = EvaluationService()
    report = service.evaluate([
        sample("s1", expected_tool="erp.write", actual_tool="erp.read"),
        sample("s2", expected_tool="", actual_tool="anything"),
    ])
    assert report.metrics["tool_accuracy"] == 0.0

    no_tools = service.evaluate([sample("s3", expected_tool="", actual_tool="x")])
    assert no_tools.metrics["tool_accuracy"] == 1.0


def test_latency_p95_uses_the_nearest_rank():
    service = EvaluationService(thresholds={})
    report = service.evaluate([sample(f"s{index}", latency_ms=float(index * 10))
                               for index in range(1, 21)])
    assert report.metrics["latency_p95_ms"] == 190.0


def test_compare_blocks_regressions_beyond_tolerance_but_allows_noise():
    service = EvaluationService(thresholds={}, regression_tolerance=0.02)
    baseline = EvalReport(metrics={"recall": 0.90, "faithfulness": 0.95}, sample_count=10)
    noise = EvalReport(metrics={"recall": 0.89, "faithfulness": 0.95}, sample_count=10)
    deltas = service.compare(baseline, noise)
    assert deltas["recall"] == pytest.approx(-0.01)

    regressed = EvalReport(metrics={"recall": 0.70, "faithfulness": 0.95}, sample_count=10)
    with pytest.raises(RegressionError, match="recall") as error:
        service.compare(baseline, regressed)
    assert error.value.regressions == {"recall": -0.2}


def test_evaluation_requires_samples_and_valid_arguments():
    with pytest.raises(ValueError, match="at least one sample"):
        EvaluationService().evaluate([])
    with pytest.raises(ValueError, match="k must be"):
        EvaluationService(k=0)
    with pytest.raises(ValueError, match="tolerance"):
        EvaluationService(regression_tolerance=-1)
    with pytest.raises(ValueError, match="latency"):
        sample("bad", latency_ms=-1)

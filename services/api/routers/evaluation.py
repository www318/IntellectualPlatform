"""IPX Eval：回归门禁 API（docs/project.md §12.2）。

无状态：输入一组评测样本，输出指标与阈值判定。CI 与 Studio 用同一套
计算逻辑，避免「报表里的分数」和「门禁用的分数」是两份实现。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services.api.security import current_user
from services.evaluation_service import EvalReport, EvalSample, EvaluationService, RegressionError

router = APIRouter()


class EvaluationReport(BaseModel):
    """``EvalReport.to_dict()``."""

    model_config = ConfigDict(extra="allow")

    metrics: dict[str, float]
    sample_count: int
    failures: list[str] = []
    passed: bool = True


class EvaluationComparison(BaseModel):
    model_config = ConfigDict(extra="allow")

    deltas: dict[str, float]
    passed: bool


class SampleBody(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    retrieved: list[str] = Field(default_factory=list, max_length=200)
    relevant: list[str] = Field(default_factory=list, max_length=200)
    claims_supported: list[bool] = Field(default_factory=list, max_length=200)
    expected_tool: str = Field(default="", max_length=120)
    actual_tool: str = Field(default="", max_length=120)
    latency_ms: float = Field(default=0.0, ge=0)


class RunBody(BaseModel):
    samples: list[SampleBody] = Field(min_length=1, max_length=1000)
    k: int = Field(default=5, ge=1, le=20)
    thresholds: dict[str, float] | None = None


class ReportBody(BaseModel):
    metrics: dict[str, float]
    sample_count: int = Field(ge=0)


class CompareBody(BaseModel):
    baseline: ReportBody
    candidate: ReportBody
    tolerance: float | None = Field(default=None, ge=0, le=1)


@router.post("/api/evaluations/run", response_model=EvaluationReport, response_model_exclude_unset=True)
def run_evaluation(body: RunBody, auth=Depends(current_user)):
    service = EvaluationService(body.thresholds, k=body.k)
    report = service.evaluate([
        EvalSample(
            sample_id=sample.id,
            retrieved=tuple(sample.retrieved),
            relevant=tuple(sample.relevant),
            claims_supported=tuple(sample.claims_supported),
            expected_tool=sample.expected_tool,
            actual_tool=sample.actual_tool,
            latency_ms=sample.latency_ms,
        )
        for sample in body.samples
    ])
    return report.to_dict()


@router.post("/api/evaluations/compare", response_model=EvaluationComparison, response_model_exclude_unset=True)
def compare_evaluation(body: CompareBody, auth=Depends(current_user)):
    """相对基线检测回退；下降超过容差时返回 409，CI 据此阻断合入。"""
    service = EvaluationService(thresholds={})
    baseline = EvalReport(metrics=dict(body.baseline.metrics), sample_count=body.baseline.sample_count)
    candidate = EvalReport(metrics=dict(body.candidate.metrics), sample_count=body.candidate.sample_count)
    try:
        deltas = service.compare(baseline, candidate, tolerance=body.tolerance)
    except RegressionError as error:
        raise HTTPException(409, {
            "detail": str(error),
            "regressions": error.regressions,
        }) from error
    return {"deltas": deltas, "passed": True}

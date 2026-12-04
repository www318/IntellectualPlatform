"""Reviewer 用量归因（B3-03-06）。

执行链：LLM Response -> Provider Usage -> record_usage(purpose='reviewer')
-> resolve_price -> ensure_cost_entry -> Cost Ledger。

归因绑定（按 model_usage 既有契约适配）：
- ``run_id``             = decision_run.execution_run_id（可空，FK 到 execution_runs）；
- ``agent_execution_id`` = change_review_reviewer_executions.id（无 FK，可放审计行）；
- ``step_id``            = decision_run_id（VARCHAR(64) 放得下 UUID）。

真实 Usage 一律取 Provider 返回的 ChatResult；估算值不进账本。
超时/失败：`price=False`，cost_status 保持 `unknown`（未知用量/未确认成本），
不虚构 Token、不记零成本。
"""
from __future__ import annotations

from typing import Any

from services.change_review.reviewer.llm_models import ReviewerCallRecord
from services.model_gateway.usage import record_usage


def record_reviewer_usage(
    db,
    tenant_id: str,
    *,
    decision_run_id: str,
    execution_run_id: str | None,
    execution_id: str,
    call: ReviewerCallRecord | None,
    status: str = "ok",
    details: dict[str, Any] | None = None,
) -> str | None:
    """记录一次 Reviewer 模型调用的真实用量；返回 usage_record_id。

    ``call=None`` 表示模型未返回任何 Usage（超时/连接失败）：
    不虚构 Token，跳过计价。
    """
    usage_status = status
    if call is None:
        return record_usage(
            db,
            tenant_id,
            "reviewer",
            status=usage_status,
            run_id=execution_run_id,
            agent_execution_id=execution_id,
            step_id=decision_run_id[:64],
            details=details,
            price=False,
        )
    # 模型已返回真实 Usage：如实计价（即使解析失败，Token 确实被消耗）。
    return record_usage(
        db,
        tenant_id,
        "reviewer",
        model=call.model,
        provider=call.provider,
        prompt_tokens=call.prompt_tokens,
        completion_tokens=call.completion_tokens,
        cached_input_tokens=call.cached_input_tokens,
        reasoning_tokens=call.reasoning_tokens,
        cache_write_tokens=call.cache_write_tokens,
        latency_ms=call.latency_ms,
        status=usage_status,
        run_id=execution_run_id,
        agent_execution_id=execution_id,
        step_id=decision_run_id[:64],
        details=details,
        price=True,
    )

"""Reviewer Engine（B3-03-04）：快照 → Prompt → 模型 → 结构化输出。

Read-only 边界：引擎只消费冻结快照与 ChatClient，不持 DB 连接、
不挂 MCP 工具、不改文件/Git、不调其他 Agent、不重新执行审查。
判断是它的全部职责。

第一版单 Reviewer 单请求：超出模型输入预算时**显式失败**
（ReviewerCallError），不静默截断。
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from services.change_review.reviewer.exceptions import (
    ReviewerCallError,
    ReviewerError,
    ReviewerInputError,
)
from services.change_review.reviewer.llm_models import (
    REVIEWER_PROMPT_VERSION,
    ReviewerCallRecord,
    ReviewerInput,
    ReviewerOutput,
)
from services.change_review.reviewer.prompt_builder import build_reviewer_prompt
from services.change_review.reviewer.response_parser import parse_reviewer_response

logger = logging.getLogger("ipx.change_review.reviewer")

#: 单请求输入上限（token 估算宁高勿低）。超过即显式失败，不截断快照。
MAX_INPUT_TOKENS = 60_000
#: 输出上限（max_tokens）；finish_reason=length 视为失败。
MAX_OUTPUT_TOKENS = 8_000

ClientFactory = Callable[[], Any]


def validate_reviewer_input(reviewer_input: ReviewerInput) -> None:
    if not reviewer_input.decision_run_id:
        raise ReviewerInputError("decision_run_id 不能为空")
    if not reviewer_input.session_id:
        raise ReviewerInputError("session_id 不能为空")
    if not reviewer_input.context_fingerprint or len(reviewer_input.context_fingerprint) != 64:
        raise ReviewerInputError("context_fingerprint 必须是 64 位十六进制")
    if not reviewer_input.context_snapshot:
        raise ReviewerInputError("context_snapshot 不能为空")
    if not reviewer_input.finding_ids():
        raise ReviewerInputError("快照中没有可审查的 Finding")
    if reviewer_input.prompt_version != REVIEWER_PROMPT_VERSION:
        raise ReviewerInputError(
            f"未知 Prompt 版本：{reviewer_input.prompt_version}；"
            f"当前仅支持 {REVIEWER_PROMPT_VERSION}"
        )


def execute_reviewer(
    reviewer_input: ReviewerInput,
    client_factory: ClientFactory,
    *,
    provider: str = "",
    max_output_tokens: int = MAX_OUTPUT_TOKENS,
) -> tuple[ReviewerOutput, ReviewerCallRecord]:
    """执行一次 Reviewer LLM 审查，返回 (裁决建议, 调用留痕)。

    ``client_factory`` 返回 `model_gateway.client.ChatClient` 或 None；
    None 表示模型不可用，显式失败（Reviewer 不允许静默降级）。
    ``provider`` 供计价归因；客户端自带 provider 属性时优先后者。
    """
    validate_reviewer_input(reviewer_input)

    messages = build_reviewer_prompt(
        reviewer_input.context_snapshot,
        reviewer_input.prompt_version or REVIEWER_PROMPT_VERSION,
        context_fingerprint=reviewer_input.context_fingerprint,
    )
    _guard_input_budget(messages)

    client = client_factory()
    if client is None:
        raise ReviewerCallError("模型不可用：Reviewer 不允许无模型降级执行")

    try:
        result = client.complete(messages, temperature=0.0, max_tokens=max_output_tokens)
    except ReviewerError:
        raise
    except Exception as error:  # noqa: BLE001 - Provider 任意传输错误统一归为调用失败
        raise ReviewerCallError(f"模型调用失败：{error}") from error
    record = ReviewerCallRecord(
        provider=getattr(client, "provider", "") or provider or "",
        model=str(getattr(result, "model", "") or getattr(client, "model", "")),
        raw_response=str(getattr(result, "text", "") or ""),
        prompt_tokens=int(getattr(result, "prompt_tokens", 0) or 0),
        completion_tokens=int(getattr(result, "completion_tokens", 0) or 0),
        cached_input_tokens=int(getattr(result, "cached_input_tokens", 0) or 0),
        reasoning_tokens=int(getattr(result, "reasoning_tokens", 0) or 0),
        cache_write_tokens=int(getattr(result, "cache_write_tokens", 0) or 0),
        latency_ms=int(getattr(result, "latency_ms", 0) or 0),
        finish_reason=str(getattr(result, "finish_reason", "") or ""),
    )
    if record.finish_reason == "length":
        raise ReviewerCallError(
            "输出被 max_tokens 截断（finish_reason=length）", call_record=record
        )

    try:
        output = parse_reviewer_response(record.raw_response, reviewer_input=reviewer_input)
    except ReviewerError as error:
        # 解析失败也必须让调用留痕（raw + 真实 usage）可落库审计。
        raise type(error)(str(error), call_record=record) from error
    return output, record


def _guard_input_budget(messages: list[dict[str, str]]) -> None:
    # 与 context_budget 同口径：CJK 按字、拉丁按字符折算，宁高勿低。
    from services.context_engine.bundle import estimate_tokens

    total = sum(estimate_tokens(message.get("content") or "") for message in messages)
    if total > MAX_INPUT_TOKENS:
        raise ReviewerCallError(
            f"输入超出单请求预算：约 {total} tokens > {MAX_INPUT_TOKENS}；"
            "第一版不支持分块，请缩减上下文预算后重试"
        )

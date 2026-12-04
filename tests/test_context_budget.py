"""整次模型调用的预算解析与装箱策略。"""
from __future__ import annotations

from services.context_engine.budget import (
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_MAX_OUTPUT,
    BudgetItem,
    available_input_budget,
    describe_limits,
    measure_messages,
    pack_by_policy,
    resolve_model_limits,
)


def test_known_model_uses_registered_window():
    limits = resolve_model_limits("doubao-pro-32k-241215")
    assert limits.known is True
    assert limits.context_window == 32_768
    assert limits.max_output == 8_192


def test_unknown_model_falls_back_to_conservative_defaults():
    limits = resolve_model_limits("some-unlisted-model")
    assert limits.known is False
    assert limits.context_window == DEFAULT_CONTEXT_WINDOW
    assert limits.max_output == DEFAULT_MAX_OUTPUT
    # 未知不等于无限：预算必须是有限正数。
    assert available_input_budget(limits, question_tokens=0) > 0


def test_explicit_limits_win_over_registry():
    limits = resolve_model_limits("doubao-pro-32k", context_window=8_000, max_output=1_000)
    assert limits.context_window == 8_000
    assert limits.max_output == 1_000
    assert limits.known is True


def test_output_reserve_never_swallows_the_whole_window():
    limits = resolve_model_limits("tiny", context_window=4_096, max_output=4_096)
    assert limits.max_output < limits.context_window


def test_available_budget_subtracts_every_reserve():
    limits = resolve_model_limits("doubao-pro-32k")
    full = available_input_budget(limits, question_tokens=0)
    reduced = available_input_budget(limits, question_tokens=500, protocol_tokens=200, tool_tokens=300)
    assert full - reduced == 1_000


def test_required_items_that_do_not_fit_are_marked_not_dropped():
    result = pack_by_policy(
        [
            BudgetItem(ref="a", kind="file", label="a", tokens=600, required=True),
            BudgetItem(ref="b", kind="file", label="b", tokens=600, required=True),
        ],
        budget_tokens=1_000,
    )
    assert result.required_exceeded is True
    assert [entry.item.ref for entry in result.included] == ["a"]
    assert result.omitted[0].reason_code == "required_exceeds_budget"
    assert result.used_tokens == 600


def test_optional_items_fill_budget_in_order():
    result = pack_by_policy(
        [
            BudgetItem(ref="conv", kind="convention", tokens=200),
            BudgetItem(ref="mem", kind="memory", tokens=300),
            BudgetItem(ref="facts", kind="fact", tokens=900),
        ],
        budget_tokens=600,
    )
    assert [entry.item.ref for entry in result.included] == ["conv", "mem"]
    assert result.omitted[0].reason_code == "context_budget"
    assert result.used_tokens == 500


def test_measure_messages_counts_text_and_tool_arguments():
    messages = [
        {"role": "system", "content": "规范"},
        {"role": "assistant", "tool_calls": [{"function": {"arguments": "{\"path\":\"a.ts\"}"}}]},
    ]
    assert measure_messages(messages) > 0
    assert measure_messages([]) == 0


def test_describe_limits_flags_over_budget_without_claiming_precision():
    limits = resolve_model_limits("doubao-pro-32k")
    described = describe_limits(limits, budget_tokens=100, measured_tokens=150)
    assert described["exceeds_budget"] is True
    assert described["estimate_method"] == "chars_per_model"
    assert described["known"] is True

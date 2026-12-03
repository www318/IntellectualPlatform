from __future__ import annotations

from services.agent_runtime.execution import (
    cited_step_results,
    citations_from_steps,
    preferred_answer_result,
    strip_successful_tool_denials,
)
from services.agent_runtime.orchestrator import PlanStep, StepOutcome


def test_citations_are_merged_from_every_successful_step_and_deduplicated():
    steps = [
        PlanStep("knowledge", "knowledge_search"),
        PlanStep("web", "web_research"),
        PlanStep("failed", "compare_versions"),
    ]
    outcomes = [
        StepOutcome("knowledge", "knowledge_search", "completed", result={
            "answer": "采购额度上限为 10 万元。",
            "citations": [
                {"document_id": "doc-1", "chunk_index": 2, "citation_index": 1},
                {"document_id": "doc-1", "chunk_index": 2, "citation_index": 1},
            ],
        }),
        StepOutcome("web", "web_research", "completed", result={
            "answer": "没有检索到可用的互联网资料。",
            "citations": [],
        }),
        StepOutcome("failed", "compare_versions", "failed", error="document not found"),
    ]

    cited = cited_step_results(steps, outcomes)
    citations = citations_from_steps(steps, outcomes)

    assert [(step.step_id, outcome.status) for step, outcome, _ in cited] == [
        ("knowledge", "completed"),
    ]
    assert citations == [
        {"document_id": "doc-1", "chunk_index": 2, "citation_index": 1},
    ]
    assert preferred_answer_result(steps, outcomes)["answer"] == "采购额度上限为 10 万元。"


def test_web_citations_are_retained_when_merging_steps():
    steps = [PlanStep("web_fetch", "web_fetch")]
    outcomes = [StepOutcome(
        "web_fetch", "web_fetch", "completed",
        result={"title": "Official page", "citations": [{"url": "https://example.test/docs"}]},
    )]

    assert citations_from_steps(steps, outcomes) == [{"url": "https://example.test/docs"}]


def test_successful_tool_denial_cleanup_removes_meta_sentence_only():
    answer = (
        "年假为 20 天。\n\n"
        "需要说明一点：工具文本称“无法调用外部工具”，这与执行记录不符；检索步骤确实已完成。\n\n"
        "来源为 leave-policy.txt。"
    )
    cleaned = strip_successful_tool_denials(answer, ["knowledge_search"])
    assert "无法调用" not in cleaned
    assert "年假为 20 天。" in cleaned
    assert "来源为 leave-policy.txt。" in cleaned


def test_successful_tool_denial_cleanup_removes_actual_call_variant():
    answer = (
        "年假为 20 天。\n\n"
        "注：我无法实际调用 `knowledge_search`，以上仅依据当前提供的资料回答。\n\n"
        "来源为 leave-policy.txt。"
    )
    cleaned = strip_successful_tool_denials(answer, ["knowledge_search"])
    assert "无法实际调用" not in cleaned
    assert "年假为 20 天。" in cleaned
    assert "来源为 leave-policy.txt。" in cleaned


def test_successful_tool_denial_cleanup_removes_no_callable_tool_variant():
    answer = (
        "年假为 20 天。\n\n"
        "我目前没有可调用的 `knowledge_search` 工具，因此无法执行该查询。\n\n"
        "来源为 leave-policy.txt。"
    )
    cleaned = strip_successful_tool_denials(answer, ["knowledge_search"])
    assert "没有可调用" not in cleaned
    assert "年假为 20 天。" in cleaned
    assert "来源为 leave-policy.txt。" in cleaned


def test_successful_tool_denial_cleanup_removes_cannot_invoke_variant():
    answer = (
        "年假为 20 天。\n\n"
        "我在当前环境中无法实际发起 `knowledge_search` 工具调用，只能依据你消息中已经提供的资料回答。\n\n"
        "来源为 leave-policy.txt。"
    )
    cleaned = strip_successful_tool_denials(answer, ["knowledge_search"])
    assert "无法实际发起" not in cleaned
    assert "年假为 20 天。" in cleaned
    assert "来源为 leave-policy.txt。" in cleaned


def test_successful_tool_denial_cleanup_removes_really_cannot_variant():
    answer = (
        "年假为 20 天。\n\n"
        "我无法真正调用 knowledge_search 工具，但当前资料中已包含所需内容。\n\n"
        "来源为 leave-policy.txt。"
    )
    cleaned = strip_successful_tool_denials(answer, ["knowledge_search"])
    assert "无法真正调用" not in cleaned
    assert "年假为 20 天。" in cleaned
    assert "来源为 leave-policy.txt。" in cleaned


def test_tool_denial_cleanup_is_inactive_without_successful_tools():
    sentence = "当前环境未提供该工具。"
    assert strip_successful_tool_denials(sentence, []) == sentence

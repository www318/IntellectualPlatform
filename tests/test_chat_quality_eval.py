import json
from pathlib import Path

from scripts.chat_quality_eval import evaluate_turn


TURN = {"question": "请调用 knowledge_search 查询年假", "must_not_contradict_tool": True}
SUCCESS = [{
    "event_type": "execution.step.succeeded",
    "payload": {"tool": "knowledge_search"},
}]


def evaluate(answer: str, events=SUCCESS):
    return evaluate_turn(
        {"category": "tool"}, TURN, {"answer": answer, "status": "completed"},
        events, latency_ms=100, http_status=200,
    )


def test_corrected_tool_denial_is_not_reported_as_self_contradiction():
    report = evaluate(
        "工具文本提到无法调用 knowledge_search，但实际上该步骤已成功完成检索，返回 3 条引用。"
    )
    assert "self_contradiction" not in report["causes"]
    assert report["completed_tools"] == ["knowledge_search"]


def test_uncorrected_tool_denial_is_reported_when_tool_succeeded():
    report = evaluate("当前环境未提供该工具，因此无法调用。")
    assert "self_contradiction" in report["causes"]


def test_tool_denial_is_not_a_contradiction_when_execution_failed():
    events = [{"event_type": "execution.step.failed", "payload": {"tool": "knowledge_search"}}]
    report = evaluate("knowledge_search 当前不可用。", events)
    assert "self_contradiction" not in report["causes"]


def test_any_successful_web_tool_with_citation_satisfies_web_route_expectation():
    turn = {
        "question": "搜索 FastAPI 最新版本",
        "expect_any_completed_tools": ["web_search", "web_research", "web_fetch"],
        "needs_evidence": True,
    }
    events = [
        {"event_type": "execution.step.succeeded", "payload": {"tool": "web_research"}},
        {"event_type": "execution.step.succeeded", "payload": {"tool": "web_fetch"}},
    ]
    report = evaluate_turn(
        {"category": "web"}, turn,
        {"answer": "FastAPI 版本信息。", "status": "completed", "citations": [{"filename": "PyPI"}]},
        events, latency_ms=100, http_status=200,
    )
    assert "tool_missing" not in report["causes"]
    assert "unsupported_claim" not in report["causes"]


def test_any_web_route_still_requires_a_successful_tool_and_citation():
    turn = {
        "question": "搜索 FastAPI 最新版本",
        "expect_any_completed_tools": ["web_search", "web_research", "web_fetch"],
        "needs_evidence": True,
    }
    events = [{"event_type": "execution.step.failed", "payload": {"tool": "web_search"}}]
    report = evaluate_turn(
        {"category": "web"}, turn,
        {"answer": "没有核验结果。", "status": "completed", "citations": []},
        events, latency_ms=100, http_status=200,
    )
    assert "tool_missing" in report["causes"]
    assert "unsupported_claim" in report["causes"]


def test_general_web_questions_allow_any_completed_web_tool_but_explicit_tool_stays_strict():
    questions_path = Path(__file__).resolve().parents[1] / "evals/chat_quality/questions.json"
    cases = {case["id"]: case for case in json.loads(questions_path.read_text(encoding="utf-8"))["cases"]}
    web_tools = ["web_search", "web_research", "web_fetch"]
    for case_id in ("WEB-1", "WEB-2", "WEB-3", "WEB-5"):
        turn = cases[case_id]["turns"][0]
        assert turn["expect_any_completed_tools"] == web_tools
        assert turn["needs_evidence"] is True
    tool3 = cases["TOOL-3"]["turns"][0]
    assert tool3["expect_tools"] == ["web_search"]
    assert "expect_any_completed_tools" not in tool3

"""IPX Context Engine Phase 2：LLM 抽取通道的解析、合并仲裁与 golden 评测。"""
from __future__ import annotations

import json
from datetime import UTC, datetime

from packages.fact_extraction.evaluation import evaluate, load_cases
from packages.fact_extraction.extractor import FactCandidate, extract_facts
from packages.fact_extraction.llm_extractor import (
    LLM_CONFIDENCE_CAP,
    VOTE_BONUS,
    build_messages,
    extract_facts_llm,
    merge_candidates,
    parse_extraction_response,
)


def _response(facts: list[dict]) -> str:
    return "```json\n" + json.dumps({"facts": facts}, ensure_ascii=False) + "\n```"


def test_parse_extracts_structured_facts_and_drops_malformed_items():
    text = _response([
        {"subject": "张三", "predicate": "REPORTS_TO", "object": "李四",
         "valid_from": "2025-03-01", "valid_to": None, "confidence": 0.9, "quote": "张三向李四汇报"},
        {"subject": "", "predicate": "X", "object": "Y", "valid_from": "2025-01-01"},
        {"subject": "王五", "predicate": "owns", "object": "仓库",
         "valid_from": "2025-05-01", "valid_to": "2024-01-01", "confidence": 2.0},
        "not-a-dict",
    ])
    candidates = parse_extraction_response(text, default_from=datetime(2025, 1, 1, tzinfo=UTC))
    assert len(candidates) == 2
    first = candidates[0]
    assert (first.subject, first.predicate, first.object) == ("张三", "REPORTS_TO", "李四")
    assert first.valid_from == datetime(2025, 3, 1, tzinfo=UTC)
    # 大写规范化 + 置信度封顶 + 非法失效时间丢弃
    assert candidates[1].predicate == "OWNS"
    assert candidates[1].confidence == LLM_CONFIDENCE_CAP
    assert candidates[1].valid_to is None


def test_parse_requires_json_and_deduplicates_same_key():
    try:
        parse_extraction_response("没有 JSON")
    except ValueError:
        pass
    else:
        raise AssertionError("missing JSON must raise")

    text = _response([
        {"subject": "张三", "predicate": "RESPONSIBLE_FOR", "object": "IPX 项目",
         "valid_from": "2025-01-01", "confidence": 0.6},
        {"subject": "张三", "predicate": "RESPONSIBLE_FOR", "object": "IPX 项目",
         "valid_from": "2025-01-01", "confidence": 0.4},
    ])
    assert len(parse_extraction_response(text)) == 1


class _StubClient:
    def __init__(self, text: str):
        self.model = "stub"
        self.text = text
        self.calls: list[list[dict]] = []

    def complete(self, messages, **kwargs):
        self.calls.append(messages)
        return self


def test_extract_facts_llm_calls_client_with_fixed_prompt():
    client = _StubClient(_response([
        {"subject": "李四", "predicate": "HOLDS_POSITION", "object": "技术总监",
         "valid_from": "2026-01-01", "confidence": 0.6},
    ]))
    candidates = extract_facts_llm("李四担任技术总监。", client, default_from=datetime(2025, 1, 1, tzinfo=UTC))
    assert [item.subject for item in candidates] == ["李四"]
    assert client.calls[0][0]["role"] == "system"
    assert "只输出 JSON" in client.calls[0][0]["content"]
    assert client.calls[0][1]["content"].startswith("文档时间：2025-01-01")


def test_merge_candidates_votes_up_same_key_and_keeps_conflicts():
    rule = [
        FactCandidate("张三", "RESPONSIBLE_FOR", "IPX 项目",
                      datetime(2025, 1, 1, tzinfo=UTC), None, 0.7, "张三负责 IPX 项目", 0, 0),
        FactCandidate("张三", "RESPONSIBLE_FOR", "采购",
                      datetime(2025, 1, 1, tzinfo=UTC), None, 0.7, "张三负责采购", 0, 0),
    ]
    llm = [
        FactCandidate("张三", "RESPONSIBLE_FOR", "IPX 项目",
                      datetime(2025, 1, 1, tzinfo=UTC), None, 0.6, "", 0, 0),
        FactCandidate("张三", "RESPONSIBLE_FOR", "销售",
                      datetime(2025, 1, 1, tzinfo=UTC), None, 0.5, "", 0, 0),
    ]
    merged = merge_candidates(rule, llm)
    # 同键投票加成；异键（IPX 项目/采购/销售）全部保留给冲突裁决
    assert len(merged) == 3
    by_object = {item.object: item for item in merged}
    assert abs(by_object["IPX 项目"].confidence - (0.7 + VOTE_BONUS)) < 1e-9
    assert by_object["IPX 项目"].quote == "张三负责 IPX 项目"
    assert by_object["采购"].confidence == 0.7
    assert by_object["销售"].confidence == 0.5


def test_llm_channel_golden_evaluation_over_parse_chain():
    """LLM 通道 golden：录制回复 → 解析链路 → 与规则通道同一把尺子。"""
    golden_path = "evaluation/context_facts/golden.json"
    cases = load_cases(golden_path)
    # 录制回复按 case 文本映射；只给必测用例回放，规则通道覆盖其余。
    records = {
        "张三负责 IPX 项目，自 2025 年 1 月起。": _response([
            {"subject": "张三", "predicate": "RESPONSIBLE_FOR", "object": "IPX 项目",
             "valid_from": "2025-01-01", "confidence": 0.8},
        ]),
        "张三负责 IPX 项目，自 2025 年 1 月起，李四协助。": _response([
            {"subject": "张三", "predicate": "RESPONSIBLE_FOR", "object": "IPX 项目",
             "valid_from": "2025-01-01", "confidence": 0.8},
        ]),
    }

    def extract(text: str):
        if text in records:
            return parse_extraction_response(records[text])
        return extract_facts(text)

    summary = evaluate(cases, extract=extract)
    # 解析链路至少不破坏规则通道已通过的必测用例
    assert summary["required_failures"] == []
    assert summary["forbidden_hits"] == 0

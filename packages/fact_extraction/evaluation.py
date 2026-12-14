"""规则抽取的 golden 集评测：精确率、召回率、禁止命中与必需用例。

评测只依赖抽取器本身，不连数据库；时间线取代由存储层单测覆盖。
``extract`` 可注入任意抽取通道（如 LLM 通道的解析链路），缺省为规则通道。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from packages.fact_extraction.extractor import extract_facts


def load_cases(path: str | Path) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return list(payload.get("cases") or [])


def _predicted(fact) -> dict[str, Any]:
    return {
        "subject": fact.subject,
        "predicate": fact.predicate,
        "object": fact.object,
        "valid_from": fact.valid_from.date().isoformat(),
        "valid_to": fact.valid_to.date().isoformat() if fact.valid_to else None,
    }


def _matches(predicted: dict[str, Any], expected: dict[str, Any]) -> bool:
    return (
        predicted["subject"] == expected["subject"]
        and predicted["predicate"] == expected["predicate"]
        and predicted["object"] == expected.get("object")
        and predicted["valid_from"] == expected["valid_from"]
        and predicted["valid_to"] == expected.get("valid_to")
    )


def _forbidden_hit(predicted: dict[str, Any], rule: dict[str, Any]) -> bool:
    for key, value in rule.items():
        if key.endswith("_contains"):
            if str(value) not in str(predicted.get(key[: -len("_contains")], "")):
                return False
        elif predicted.get(key) != value:
            return False
    return True


def evaluate(
    cases: list[dict[str, Any]],
    extract: Callable[[str], list] | None = None,
) -> dict[str, Any]:
    extract_fn = extract or extract_facts
    results = []
    total_expected = total_matched = total_predicted = 0
    forbidden_hits = 0
    required_failures: list[str] = []
    for case in cases:
        predicted = [_predicted(fact) for fact in extract_fn(case["text"])]
        expected = list(case.get("expected") or [])
        unused = list(range(len(predicted)))
        matched = 0
        false_negatives = []
        for item in expected:
            hit = next((index for index in unused if _matches(predicted[index], item)), None)
            if hit is None:
                false_negatives.append(item)
            else:
                unused.remove(hit)
                matched += 1
        false_positives = [predicted[index] for index in unused]
        hits = [
            predicted_fact
            for rule in case.get("forbidden") or []
            for predicted_fact in predicted
            if _forbidden_hit(predicted_fact, rule)
        ]
        forbidden_hits += len(hits)
        passed = not false_negatives and not hits
        if case.get("required") and not passed:
            required_failures.append(case["name"])
        total_expected += len(expected)
        total_matched += matched
        total_predicted += len(predicted)
        results.append({
            "name": case["name"],
            "scenario": case.get("scenario", ""),
            "required": bool(case.get("required")),
            "passed": passed,
            "expected": len(expected),
            "matched": matched,
            "false_positives": false_positives,
            "false_negatives": false_negatives,
            "forbidden_hits": hits,
        })
    precision = total_matched / total_predicted if total_predicted else 1.0
    recall = total_matched / total_expected if total_expected else 1.0
    return {
        "cases": results,
        "expected": total_expected,
        "matched": total_matched,
        "predicted": total_predicted,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "forbidden_hits": forbidden_hits,
        "required_failures": required_failures,
    }

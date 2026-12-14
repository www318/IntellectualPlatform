#!/usr/bin/env python3
"""对规则抽取跑 golden 集，输出精确率/召回率与未命中用例。

    python3 scripts/evaluate_context_facts.py
    python3 scripts/evaluate_context_facts.py --json
    # LLM 通道：用录制的模型回复评测解析+仲裁链路（不连真实 LLM）
    python3 scripts/evaluate_context_facts.py --llm-records evaluation/context_facts/llm_records.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.fact_extraction.evaluation import evaluate, load_cases  # noqa: E402

# evaluation/ 是结构化 golden 集与评测器；evals/ 只保留 chat 质量历史结果。
DEFAULT = ROOT / "evaluation/context_facts/golden.json"


def llm_record_extractor(records_path: str):
    """按 case 名取录制回复，走 parse_extraction_response 的完整解析链路。"""
    from packages.fact_extraction.llm_extractor import parse_extraction_response

    records = json.loads(Path(records_path).read_text(encoding="utf-8"))
    responses = records.get("responses") or {}

    def extract(text: str):
        # 评测器按 case 顺序调用；用 text 前缀匹配录制回复（键为 case 名）。
        for name, response in responses.items():
            case_text = (records.get("case_texts") or {}).get(name)
            if case_text == text or (case_text is None and text.startswith(name)):
                return parse_extraction_response(response)
        return parse_extraction_response(responses.get(text, "{}"))

    return extract


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IPX Context 事实抽取 golden 评测")
    parser.add_argument("--cases", default=str(DEFAULT))
    parser.add_argument("--llm-records", default=None,
                        help="录制的 LLM 回复（JSON，responses: {case_name: text}）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    extract = llm_record_extractor(args.llm_records) if args.llm_records else None
    summary = evaluate(load_cases(args.cases), extract=extract)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for case in summary["cases"]:
            mark = "PASS" if case["passed"] else ("MISS" if not case["required"] else "FAIL")
            print(f"[{mark}] {case['name']}  expected={case['expected']} matched={case['matched']}")
            for item in case["false_negatives"]:
                print(f"       missing: {item}")
            for item in case["false_positives"]:
                print(f"       extra:   {item}")
            for item in case["forbidden_hits"]:
                print(f"       forbidden: {item}")
        print(
            f"\nprecision={summary['precision']} recall={summary['recall']} "
            f"predicted={summary['predicted']} matched={summary['matched']} "
            f"forbidden={summary['forbidden_hits']}"
        )
    failed = summary["required_failures"] or summary["forbidden_hits"]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

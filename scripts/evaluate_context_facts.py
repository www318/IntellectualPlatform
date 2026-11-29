#!/usr/bin/env python3
"""对规则抽取跑 golden 集，输出精确率/召回率与未命中用例。

    python3 scripts/evaluate_context_facts.py
    python3 scripts/evaluate_context_facts.py --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.context_engine.evaluation import evaluate, load_cases  # noqa: E402

DEFAULT = ROOT / "evaluation/context_facts/golden.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IPX Context 事实抽取 golden 评测")
    parser.add_argument("--cases", default=str(DEFAULT))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    summary = evaluate(load_cases(args.cases))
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

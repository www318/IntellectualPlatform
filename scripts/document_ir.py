#!/usr/bin/env python3
"""把 PDF 转成 IPXDocumentIR，便于检查版面与分块结果。

用法::

    python3 scripts/document_ir.py report.pdf --format markdown
    python3 scripts/document_ir.py report.pdf --format json --chunks
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.document_intelligence import analyze_pdf, chunk_document, render_markdown, render_text  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PDF → IPXDocumentIR 检查工具")
    parser.add_argument("pdf", help="PDF 文件路径")
    parser.add_argument("--format", choices=("json", "markdown", "text"), default="json")
    parser.add_argument("--chunks", action="store_true", help="输出结构化分块而不是整篇 IR")
    parser.add_argument("--target-chars", type=int, default=600)
    parser.add_argument("--parent-chars", type=int, default=1800)
    args = parser.parse_args(argv)

    path = Path(args.pdf)
    document = analyze_pdf(path.read_bytes(), document_id=path.stem, source=path.name)
    problems = document.validate()
    if problems:
        print("IR validation problems:\n- " + "\n- ".join(problems), file=sys.stderr)

    if args.chunks:
        chunks = chunk_document(document, target_chars=args.target_chars, parent_chars=args.parent_chars)
        print(json.dumps([chunk.to_dict() for chunk in chunks], ensure_ascii=False, indent=2))
    elif args.format == "json":
        print(json.dumps(document.to_dict(), ensure_ascii=False, indent=2))
    elif args.format == "markdown":
        print(render_markdown(document))
    else:
        print(render_text(document).text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

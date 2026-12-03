#!/usr/bin/env python3
"""校验 Diagram Skill 生成的 HTML/SVG 是否自包含且无危险内容。

只允许内联 SVG 与内联 CSS：脚本、iframe、外部字体/图片/样式、事件属性和
``javascript:`` 链接一律拒绝。这不是完整的 HTML 审计，但能挡住“生成的图
偷偷加载远程资源或执行脚本”这类交付风险。

用法：
    python3 scripts/validate_diagram_html.py diagram.html [--json]

有 error 时退出码为 1；只有 warning 时退出码为 0。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

MAX_BYTES = 2 * 1024 * 1024
MAX_NODES = 9
FORBIDDEN_TAGS = {
    "script", "iframe", "object", "embed", "base", "form", "link", "meta",
}
EXTERNAL_URL = re.compile(r"^(?:https?:)?//", re.IGNORECASE)
CSS_EXTERNAL_URL = re.compile(r"url\(\s*['\"]?(?:https?:)?//", re.IGNORECASE)


class _Scanner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.svg_depth = 0
        self.has_svg = False
        self.has_svg_title = False
        self.has_svg_desc = False
        self.nodes = 0
        self.connectors = 0
        self.in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name in FORBIDDEN_TAGS:
            if name == "meta" and not any(
                (key or "").lower() == "http-equiv" and (value or "").lower() == "refresh"
                for key, value in attrs
            ):
                pass
            else:
                self.errors.append(f"forbidden tag <{name}>")
        if name == "svg":
            self.svg_depth += 1
            self.has_svg = True
        elif name == "title" and self.svg_depth:
            self.has_svg_title = True
        elif name == "desc" and self.svg_depth:
            self.has_svg_desc = True
        elif name in {"rect", "circle"}:
            self.nodes += 1
        elif name in {"line", "polyline", "path"}:
            self.connectors += 1
        elif name == "style":
            self.in_style = True
        for key, value in attrs:
            attribute = (key or "").lower()
            raw = value or ""
            if attribute.startswith("on"):
                self.errors.append(f"event handler attribute {attribute} on <{name}>")
            if attribute in {"src"}:
                if not raw.lower().startswith("data:image/"):
                    self.errors.append(f"external src on <{name}>: {raw[:120]}")
            if attribute in {"href", "xlink:href"}:
                if raw and not raw.startswith("#"):
                    self.errors.append(f"external href on <{name}>: {raw[:120]}")
            if attribute == "style" and CSS_EXTERNAL_URL.search(raw):
                self.errors.append(f"external CSS url() on <{name}>")
            if attribute == "http-equiv" and name == "meta" and raw.lower() == "refresh":
                self.errors.append("meta refresh is not allowed")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name == "svg" and self.svg_depth:
            self.svg_depth -= 1
        if name == "style":
            self.in_style = False

    def handle_data(self, data: str) -> None:
        if self.in_style and CSS_EXTERNAL_URL.search(data):
            self.errors.append("external CSS url() in <style>")


def validate_text(text: str, *, path: str = "") -> dict:
    result: dict[str, object] = {"path": path, "errors": [], "warnings": []}
    if len(text.encode("utf-8")) > MAX_BYTES:
        result["errors"].append(f"file exceeds {MAX_BYTES} bytes")
        return result
    scanner = _Scanner()
    try:
        scanner.feed(text)
        scanner.close()
    except Exception as error:  # malformed HTML should fail closed
        result["errors"].append(f"cannot parse HTML: {error}")
        return result
    errors = list(scanner.errors)
    warnings = list(scanner.warnings)
    if not scanner.has_svg:
        warnings.append("no <svg> element found")
    if not scanner.has_svg_title:
        warnings.append("SVG is missing <title>")
    if not scanner.has_svg_desc:
        warnings.append("SVG is missing <desc>")
    if scanner.nodes > MAX_NODES:
        warnings.append(f"{scanner.nodes} nodes exceeds the IPX profile limit of {MAX_NODES}")
    if scanner.connectors > 12:
        warnings.append(f"{scanner.connectors} connectors exceeds the IPX profile limit of 12")
    result["errors"] = errors
    result["warnings"] = warnings
    return result


def validate_file(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return {"path": str(path), "errors": ["file is not UTF-8"], "warnings": []}
    return validate_text(text, path=str(path))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a self-contained diagram HTML/SVG")
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    reports = [validate_file(path) for path in args.files]
    failed = False
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        for report in reports:
            print(f"{report['path']}: {len(report['errors'])} error(s), {len(report['warnings'])} warning(s)")
            for error in report["errors"]:
                print(f"  error: {error}")
            for warning in report["warnings"]:
                print(f"  warning: {warning}")
    failed = any(report["errors"] for report in reports)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Diagram Skill 输出校验：自包含 HTML 通过，危险内容被拒绝。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "validate_diagram_html", ROOT / "scripts" / "validate_diagram_html.py",
)
validate_diagram_html = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(validate_diagram_html)


def _valid() -> str:
    return """<!doctype html>
<html><head><meta charset="utf-8"><style>body{background:#f7f7f5}h1{font-family:Inter}</style></head>
<body><svg viewBox="0 0 200 100" role="img">
<title>IPX Run 生命周期</title><desc>从排队到完成的流程</desc>
<rect x="10" y="10" width="80" height="30" rx="8"></rect>
<line x1="90" y1="25" x2="120" y2="25"></line>
</svg></body></html>"""


def test_self_contained_diagram_passes():
    report = validate_diagram_html.validate_text(_valid(), path="diagram.html")
    assert report["errors"] == []
    assert report["warnings"] == []


def test_script_and_event_handler_are_rejected():
    html = _valid().replace("</svg>", '<script>alert(1)</script></svg>')
    assert any("script" in error for error in validate_diagram_html.validate_text(html)["errors"])

    html = _valid().replace("<rect", '<rect onclick="x()"')
    assert any("onclick" in error for error in validate_diagram_html.validate_text(html)["errors"])


def test_external_assets_are_rejected():
    html = _valid().replace("<rect", '<image src="https://example.com/a.png"></image><rect')
    errors = validate_diagram_html.validate_text(html)["errors"]
    assert any("external src" in error for error in errors)

    html = _valid().replace("<rect", '<a href="https://example.com"><rect')
    errors = validate_diagram_html.validate_text(html)["errors"]
    assert any("external href" in error for error in errors)

    html = _valid().replace("body{background:#f7f7f5}", "body{background:url(https://x.test/a.png)}")
    errors = validate_diagram_html.validate_text(html)["errors"]
    assert any("CSS url" in error for error in errors)


def test_javascript_link_is_rejected():
    html = _valid().replace("<rect", '<a href="javascript:alert(1)"><rect')
    errors = validate_diagram_html.validate_text(html)["errors"]
    assert any("external href" in error for error in errors)


def test_missing_title_is_a_warning_only():
    html = _valid().replace("<title>IPX Run 生命周期</title>", "")
    report = validate_diagram_html.validate_text(html)
    assert report["errors"] == []
    assert any("title" in warning for warning in report["warnings"])

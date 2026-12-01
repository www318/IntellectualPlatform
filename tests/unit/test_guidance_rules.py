"""确定性检查规则：命中、保守跳过、行号、去重、截断与固定 limits。"""
from __future__ import annotations

from services.guidance.checks import BASE_LIMITS, fenced_code_blocks, verify


def scan(content: str, path: str = "web/src/component.tsx"):
    return verify([{"path": path, "content": content}])


def rule_ids(report) -> list[str]:
    return [finding.rule_id for finding in report.findings]


def test_hand_written_modal_is_reported_but_native_dialog_is_not():
    hand_written = (
        '<div class="overlay" role="dialog" style="position: fixed">\n'
        "  <p>Confirm</p>\n"
        "</div>\n"
    )
    report = scan(hand_written)
    assert "legacy.custom-modal" in rule_ids(report)

    native = '<dialog open>\n  <form method="dialog"><button>OK</button></form>\n</dialog>\n'
    assert "legacy.custom-modal" not in rule_ids(scan(native, "web/index.html"))


def test_clickable_div_requires_role_or_tabindex():
    report = scan('<div class="card" onclick="selectCard()">Open</div>')
    assert "a11y.clickable-div" in rule_ids(report)

    accessible = (
        '<div class="card" role="button" tabindex="0" onclick="selectCard()">Open</div>'
    )
    assert "a11y.clickable-div" not in rule_ids(scan(accessible))


def test_input_without_label_is_reported():
    report = scan('<input type="email" name="email">', "web/src/Form.tsx")
    assert "a11y.input-without-label" in rule_ids(report)

    labelled = '<label for="email">Email</label>\n<input id="email" type="email">'
    assert "a11y.input-without-label" not in rule_ids(scan(labelled, "web/src/Form.tsx"))


def test_animation_without_reduced_motion_is_reported():
    report = scan(
        "@keyframes fade { from { opacity: 0 } to { opacity: 1 } }",
        "web/src/styles.css",
    )
    assert "a11y.no-reduced-motion" in rule_ids(report)


def test_dangerous_html_respects_sanitizer():
    report = scan(
        "export function Panel({ html }) {\n"
        "  return <div dangerouslySetInnerHTML={{ __html: html }} />;\n"
        "}\n"
    )
    assert "security.dangerous-html" in rule_ids(report)

    sanitized = (
        'import DOMPurify from "dompurify";\n'
        "export const clean = DOMPurify.sanitize(html);\n"
        "export function Panel() {\n"
        "  return <div dangerouslySetInnerHTML={{ __html: clean }} />;\n"
        "}\n"
    )
    assert "security.dangerous-html" not in rule_ids(scan(sanitized))


def test_blank_target_requires_rel():
    report = scan('<a href="https://example.com" target="_blank">Docs</a>', "web/index.html")
    assert "security.blank-target" in rule_ids(report)

    safe = (
        '<a href="https://example.com" target="_blank" rel="noopener noreferrer">'
        "Docs</a>"
    )
    assert "security.blank-target" not in rule_ids(scan(safe, "web/index.html"))


def test_line_numbers_follow_match_offset():
    content = 'const a = 1;\nconst b = 2;\n<div onclick="go()">Go</div>\n'
    report = scan(content)
    finding = next(item for item in report.findings if item.rule_id == "a11y.clickable-div")
    assert finding.line == 3


def test_same_rule_reports_at_most_once_per_file():
    content = '<div onclick="one()">One</div>\n<div onclick="two()">Two</div>\n'
    report = scan(content)
    clickable = [item for item in report.findings if item.rule_id == "a11y.clickable-div"]
    assert len(clickable) == 1


def test_more_than_hundred_findings_is_truncated_and_flagged():
    files = [
        {"path": f"web/src/component-{index}.tsx", "content": '<div onclick="go()">Go</div>'}
        for index in range(120)
    ]
    report = verify(files)
    assert len(report.findings) == 100
    assert report.summary["error"] == 120
    assert report.summary["truncated"] is True
    assert report.limits == BASE_LIMITS


def test_every_report_carries_limits_and_scan_stats():
    content = '<div onclick="go()">Go</div>'
    report = scan(content)
    assert report.limits == BASE_LIMITS
    assert report.scanned == {"files": 1, "code_blocks": 0, "chars": len(content)}
    assert set(report.summary) >= {"error", "warning", "info"}


def test_fenced_code_blocks_infer_path_from_language():
    markdown = (
        "说明\n```tsx\n<div onclick=\"go()\">Go</div>\n```\n"
        "```\nplain text\n```\n"
    )
    blocks = fenced_code_blocks(markdown)
    assert [block["path"] for block in blocks] == ["answer-1.tsx", "answer-2.md"]

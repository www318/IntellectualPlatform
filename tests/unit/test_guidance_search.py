"""确定性检索：同义词扩展、排序稳定、阈值、环境调整、路径 glob 与摘要长度。"""
from __future__ import annotations

from services.guidance.models import Guide
from services.guidance.search import MIN_SCORE, SNIPPET_CHARS, search, snippet

CONTENT_HASH = "9f1c2b3d" + "0" * 56


def guide(**overrides) -> Guide:
    values = dict(
        release_id="release-1",
        slug="animate-to-from-top-layer",
        title="Animate to and from the top layer",
        summary="Use the top layer and dialog/popover APIs instead of hand-rolled overlays.",
        body="Dialog and popover content moves into the top layer. " * 40,
        fallback="",
        tags=("dialog", "animation", "css"),
        technologies=("html", "css"),
        environments=("web",),
        applies_to=("*.tsx",),
        baseline={},
        checks=(),
        safety={},
        source_path="guides/animate-to-from-top-layer.md",
        source_url="https://github.com/GoogleChrome/modern-web-guidance",
        content_hash=CONTENT_HASH,
        char_count=2000,
    )
    values.update(overrides)
    return Guide(**values)


def test_chinese_query_expands_and_hits_dialog_guide():
    result = search([guide()], "实现一个确认弹窗")

    assert result.matches
    assert "dialog" in result.queried_terms
    assert "dialog" in result.matches[0].matched_terms


def test_same_query_is_deterministic():
    guides = [guide(), guide(slug="b-guide", title="Popover basics"),
              guide(slug="c-guide", title="CSS grid layout", tags=("css", "grid"))]

    first = search(guides, "dialog popover css")
    second = search(guides, "dialog popover css")

    assert [(m.guide.slug, m.score, m.matched_terms) for m in first.matches] == [
        (m.guide.slug, m.score, m.matched_terms) for m in second.matches
    ]


def test_below_min_score_is_not_returned():
    result = search([guide()], "quantum chromodynamics neutrino")

    assert result.matches == ()
    assert result.queried_terms  # 仍然回显查询词，便于解释


def test_environment_mismatch_costs_three_points():
    web = search([guide(environments=("web",))], "dialog popover").matches[0]
    desktop = search([guide(environments=("tauri-macos",))], "dialog popover").matches[0]

    assert web.score - desktop.score == 3
    assert desktop.score >= MIN_SCORE


def test_path_glob_matches_nested_file_and_adds_four_points():
    without_path = search([guide()], "dialog popover").matches[0]
    with_path = search(
        [guide()], "dialog popover", paths=("web/src/components/ConfirmDialog.tsx",)
    ).matches[0]

    assert with_path.score - without_path.score == 4


def test_snippet_stays_within_limit():
    long_text = "first paragraph " * 100
    text = snippet(guide(summary="", body=long_text))

    assert len(text) <= SNIPPET_CHARS
    assert text.endswith("…")


def test_snippet_prefers_summary():
    assert snippet(guide(summary="Short summary.", body="Long body " * 100)) == "Short summary."

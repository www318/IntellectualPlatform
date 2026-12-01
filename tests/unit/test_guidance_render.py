"""渲染与预算：截断标记、省略字符数、来源三元组与 5000 字符上限。"""
from __future__ import annotations

from services.guidance.corpus import Release
from services.guidance.models import Guide, GuideMatch
from services.guidance.render import (
    GUIDE_CHARS,
    MIN_RENDER_CHARS,
    excerpt,
    render_matches,
)

CONTENT_HASH = "9f1c2b3d" + "0" * 56
RELEASE = Release(id="0c3f9a1b-1234-5678-9abc-def012345678")


def guide(**overrides) -> Guide:
    values = dict(
        release_id=RELEASE.id,
        slug="animate-to-from-top-layer",
        title="Animate to and from the top layer",
        summary="Use the top layer.",
        body="Dialog content " * 400,
        fallback="",
        tags=("dialog",),
        technologies=("html",),
        environments=("web",),
        applies_to=("*.tsx",),
        content_hash=CONTENT_HASH,
        char_count=6000,
    )
    values.update(overrides)
    return Guide(**values)


def match(slug: str = "animate-to-from-top-layer", body: str | None = None) -> GuideMatch:
    overrides = {"slug": slug}
    if body is not None:
        overrides["body"] = body
    return GuideMatch(
        guide=guide(**overrides), score=11, title_hits=1, matched_terms=("dialog",)
    )


def test_excerpt_truncates_long_body_and_counts_omitted():
    body = "A" * 5000

    text, truncated, omitted = excerpt(body)

    assert truncated
    assert len(text) <= GUIDE_CHARS
    assert text.endswith("…")
    assert omitted == len(body) - len(text)


def test_excerpt_leaves_short_body_untouched():
    text, truncated, omitted = excerpt("short body")

    assert (text, truncated, omitted) == ("short body", False, 0)


def test_render_keeps_source_triplet_when_truncated():
    rendered, injected = render_matches([match()], RELEASE)

    assert len(rendered) == 1
    item = rendered[0]
    assert item.truncated
    assert item.chars == len(item.text) <= GUIDE_CHARS
    assert RELEASE.id[:8] in item.source
    assert item.slug in item.source
    assert CONTENT_HASH[:8] in item.source
    assert injected <= 5000


def test_render_respects_budget_for_ten_long_guides():
    matches = [match(slug=f"guide-{index}", body="dialog " * 500) for index in range(10)]
    assert all(len(item.guide.body) >= 3000 for item in matches)

    rendered, injected = render_matches(matches, RELEASE, budget_chars=5000)

    assert rendered
    assert injected <= 5000
    assert sum(item.chars for item in rendered) <= 5000
    assert all(item.chars <= GUIDE_CHARS for item in rendered)
    # 每篇截断后仍保留来源三元组（release / slug / content_hash）。
    for item in rendered:
        assert RELEASE.id[:8] in item.source
        assert item.slug in item.source
        assert CONTENT_HASH[:8] in item.source
    # 预算与篇数上限共同生效：不会把 10 篇全部塞满。
    assert len(rendered) < len(matches)


def test_render_stops_when_remaining_budget_is_too_small():
    matches = [match(slug="full", body="x" * 5000)]

    rendered, injected = render_matches(matches, RELEASE, budget_chars=MIN_RENDER_CHARS - 1)

    assert rendered == ()
    assert injected == 0

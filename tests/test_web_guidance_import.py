"""Import pipeline for the modern-web-guidance snapshots."""
from __future__ import annotations

import json
import shutil
import socket
from pathlib import Path

import psycopg
import pytest

from conftest import TEST_DATABASE_URL
from scripts.import_web_guidance import import_snapshot, load_snapshot
from services.guidance.models import Guide
from services.guidance.search import search

ROOT = Path(__file__).resolve().parents[1]
# 离线验证语料：IPX 自写的 8 篇，只用于跑通导入/检索链路，不是上游正文。
VENDOR = ROOT / "tests/fixtures/web_guidance/offline-2026-12-01"
# 真实上游快照：固定 commit，导入器默认识别它。
UPSTREAM = ROOT / "vendor/modern-web-guidance/9eb7c2884b645e85d6da1731fcaa96f5146f01a6"


def _write_snapshot(root: Path, guides: dict[str, str], guide_count: int | None = None) -> Path:
    (root / "guides").mkdir(parents=True, exist_ok=True)
    (root / "LICENSE").write_text("Apache License 2.0\n", encoding="utf-8")
    (root / "NOTICE").write_text("test notice\n", encoding="utf-8")
    (root / "SOURCE.json").write_text(
        json.dumps(
            {
                "repository": "https://github.com/GoogleChrome/modern-web-guidance",
                "commit": "test-commit",
                "license": "Apache-2.0",
                "guide_count": len(guides) if guide_count is None else guide_count,
            }
        ),
        encoding="utf-8",
    )
    for name, body in guides.items():
        path = root / "guides" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    return root


def _scalar(connection, sql: str, params: tuple = ()):  # noqa: ANN001
    return connection.execute(sql, params).fetchone()[0]


def test_load_vendor_snapshot_is_stable():
    snapshot = load_snapshot(VENDOR)

    assert len(snapshot.guides) == 8
    assert snapshot.declared_count == 8
    assert snapshot.source == "GoogleChrome/modern-web-guidance"
    assert len(snapshot.manifest_hash) == 64
    assert load_snapshot(VENDOR).manifest_hash == snapshot.manifest_hash

    dialog = next(g for g in snapshot.guides if g.slug == "native-dialog-and-top-layer")
    assert dialog.title == "Native dialog and the top layer"
    assert "html" in dialog.technologies
    assert dialog.environments == ("web",)
    assert dialog.tags
    assert dialog.fallback
    assert len(dialog.content_hash) == 64


def test_import_twice_creates_one_release():
    snapshot = load_snapshot(VENDOR)

    first = import_snapshot(TEST_DATABASE_URL, snapshot)
    assert first["status"] == "imported"
    assert first["counts"]["added"] == 8

    second = import_snapshot(TEST_DATABASE_URL, snapshot)
    assert second["status"] == "unchanged"
    assert second["release_id"] == first["release_id"]
    assert second["counts"]["unchanged"] == 8

    with psycopg.connect(TEST_DATABASE_URL) as connection:
        assert _scalar(connection, "SELECT count(*) FROM guidance_releases") == 1
        assert _scalar(connection, "SELECT count(*) FROM guidance_guides") == 8


def test_changed_guide_creates_new_release_and_keeps_old(tmp_path: Path):
    snapshot = load_snapshot(VENDOR)
    first = import_snapshot(TEST_DATABASE_URL, snapshot)

    copy = tmp_path / "snapshot"
    shutil.copytree(VENDOR, copy)
    guide_path = copy / "guides/native-dialog-and-top-layer.md"
    guide_path.write_text(
        guide_path.read_text(encoding="utf-8") + "\n\nExtra paragraph for the diff test.\n",
        encoding="utf-8",
    )

    changed = load_snapshot(copy)
    assert changed.manifest_hash != snapshot.manifest_hash

    second = import_snapshot(TEST_DATABASE_URL, changed)
    assert second["status"] == "imported"
    assert second["counts"]["changed"] == 1
    assert second["diff"]["changed"] == ["native-dialog-and-top-layer"]

    with psycopg.connect(TEST_DATABASE_URL) as connection:
        assert _scalar(connection, "SELECT count(*) FROM guidance_releases") == 2
        old_count = _scalar(
            connection,
            "SELECT count(*) FROM guidance_guides WHERE release_id = %s",
            (first["release_id"],),
        )
        assert old_count == 8
        old_title = _scalar(
            connection,
            "SELECT title FROM guidance_guides WHERE release_id = %s AND slug = %s",
            (first["release_id"], "native-dialog-and-top-layer"),
        )
        assert old_title == "Native dialog and the top layer"


def test_nested_category_layout_is_scanned(tmp_path: Path):
    root = _write_snapshot(
        tmp_path / "nested",
        {
            "css/animate-to-intrinsic-sizes.md": "# Animate\n\nUse interpolate-size.\n",
            "html/dialog.md": "# Dialog\n\nUse the native <dialog> element.\n",
        },
    )
    metadata = json.loads((root / "SOURCE.json").read_text(encoding="utf-8"))
    metadata["upstream_path_prefix"] = "skills/modern-web-guidance"
    (root / "SOURCE.json").write_text(json.dumps(metadata), encoding="utf-8")

    snapshot = load_snapshot(root)

    assert sorted(guide.slug for guide in snapshot.guides) == [
        "animate-to-intrinsic-sizes",
        "dialog",
    ]
    dialog = next(guide for guide in snapshot.guides if guide.slug == "dialog")
    assert dialog.source_path == "guides/html/dialog.md"
    assert dialog.source_url.endswith(
        "/blob/test-commit/skills/modern-web-guidance/guides/html/dialog.md"
    )


def test_duplicate_slug_is_rejected(tmp_path: Path):
    root = _write_snapshot(
        tmp_path / "duplicate",
        {
            "css/dialog.md": "# CSS dialog\n",
            "html/dialog.md": "# HTML dialog\n",
        },
    )

    with pytest.raises(SystemExit):
        load_snapshot(root)


def test_upstream_snapshot_matches_declared_count():
    snapshot = load_snapshot(UPSTREAM)

    assert len(snapshot.guides) == snapshot.declared_count
    assert len({guide.slug for guide in snapshot.guides}) == len(snapshot.guides)
    dialog = next(guide for guide in snapshot.guides if guide.slug == "dialog")
    assert "/blob/9eb7c28" in dialog.source_url
    assert "skills/modern-web-guidance/guides/ui-components/dialog.md" in dialog.source_url


def test_empty_guides_requires_allow_partial(tmp_path: Path):
    root = _write_snapshot(tmp_path / "empty", {}, guide_count=0)

    with pytest.raises(SystemExit):
        load_snapshot(root)

    partial = load_snapshot(root, allow_partial=True)
    assert partial.guides == ()
    assert "partial import" in partial.notes


def test_safety_cleaning_keeps_code_blocks(tmp_path: Path):
    body = (
        "---\n"
        "name: safety-sample\n"
        "title: Safety sample\n"
        "description: Checks the sanitizer.\n"
        "---\n\n"
        "# Safety sample\n\n"
        'Outside <script>alert(1)</script> and <button onclick="evil()">go</button>.\n\n'
        "```html\n"
        '<script>alert("kept")</script>\n'
        "```\n"
    )
    root = _write_snapshot(tmp_path / "unsafe", {"safety-sample.md": body})

    guide = load_snapshot(root).guides[0]

    assert "<script>alert(1)</script>" not in guide.body
    assert "onclick=" not in guide.body
    assert '<script>alert("kept")</script>' in guide.body
    assert guide.safety["stripped"]["script"] == 1
    assert guide.safety["stripped"]["event_attributes"] == 1


def test_import_and_search_do_not_touch_the_network(monkeypatch):
    def _boom(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)

    # 一次导入加载：读取本地快照并解析，不访问外网。
    snapshot = load_snapshot(VENDOR)
    assert len(snapshot.guides) == 8
    assert snapshot.manifest_hash

    # 一次检索：只用内存中的 Guide 列表，不访问外网。
    guides = [
        Guide(
            release_id="release-1",
            slug=guide.slug,
            title=guide.title,
            summary=guide.summary,
            body=guide.body,
            fallback=guide.fallback,
            tags=guide.tags,
            technologies=guide.technologies,
            environments=guide.environments,
            applies_to=guide.applies_to,
            baseline=guide.baseline,
            checks=guide.checks,
            safety=guide.safety,
            source_path=guide.source_path,
            source_url=guide.source_url,
            content_hash=guide.content_hash,
            char_count=guide.char_count,
        )
        for guide in snapshot.guides
    ]
    result = search(guides, "用 React 实现一个确认弹窗", technologies=("react",))

    assert result.matches
    assert "dialog" in result.queried_terms

#!/usr/bin/env python3
"""Import an offline ``modern-web-guidance`` snapshot into PostgreSQL.

Guides are treated as untrusted content: fenced code blocks are preserved as-is,
while ``<script>`` / ``<iframe>`` / ``<style>`` blocks and ``on*`` event
attributes outside those blocks are stripped before storage. Suspicious prompt
injection phrases are recorded in ``safety_json`` without rewriting the body.

The script only opens the management PostgreSQL connection. It never imports
``services.api.database``, never reads tenant data and never touches the network.

    python scripts/import_web_guidance.py --dry-run
    python scripts/import_web_guidance.py --dsn "$IPX_MIGRATION_DATABASE_URL"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.skill_sdk.manifest import SkillValidationError, parse_front_matter  # noqa: E402
from psycopg import connect  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

DEFAULT_SOURCE = "vendor/modern-web-guidance/9eb7c2884b645e85d6da1731fcaa96f5146f01a6"
DEFAULT_SOURCE_NAME = "GoogleChrome/modern-web-guidance"
COUNT_DEVIATION_LIMIT = 0.05

CONTENT_HASH_KEYS = (
    "slug",
    "title",
    "summary",
    "body",
    "fallback",
    "tags",
    "technologies",
    "environments",
    "applies_to",
    "baseline",
    "checks",
)

TECHNOLOGY_TERMS = ("html", "css", "javascript", "react", "vue", "svelte", "aria", "web-components")

TECHNOLOGY_GLOBS: dict[str, tuple[str, ...]] = {
    "html": ("*.html",),
    "css": ("*.css", "*.scss"),
    "javascript": ("*.js", "*.ts", "*.tsx", "*.jsx"),
    "react": ("*.tsx", "*.jsx"),
    "vue": ("*.vue",),
    "svelte": ("*.svelte",),
    "web-components": ("*.js", "*.ts"),
}

TAG_TERMS: dict[str, str] = {
    "dialog": "dialog",
    "modal": "modal",
    "popover": "popover",
    "tooltip": "tooltip",
    "container": "container-queries",
    "css": "css",
    "html": "html",
    "javascript": "javascript",
    "accessibility": "accessibility",
    "focus": "focus",
    "keyboard": "keyboard",
    "form": "forms",
    "validation": "validation",
    "image": "images",
    "performance": "performance",
    "oklch": "oklch",
    "color": "color",
    "dark": "dark-mode",
    "transition": "view-transitions",
    "animation": "animation",
    "navigation": "navigation",
    "responsive": "responsive",
    "layout": "layout",
    "inert": "inert",
    "lazy": "lazy-loading",
    "aria": "aria",
}

INJECTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "ignore-previous-instructions": re.compile(
        r"ignore\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above)\s+(?:instructions|prompts?)",
        re.IGNORECASE,
    ),
    "disregard-previous-instructions": re.compile(
        r"disregard\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above)\s+"
        r"(?:instructions|prompts?)",
        re.IGNORECASE,
    ),
    "system-prompt": re.compile(r"\bsystem\s+prompt\b", re.IGNORECASE),
    "system-instructions": re.compile(r"\bsystem\s+instructions\b", re.IGNORECASE),
    "ignored-chinese-instructions": re.compile(
        r"忽略(?:之前|此前|上述|以上|前面)的?(?:指令|指示|提示|要求)"
    ),
}

_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_BLOCK_TAG_RE = re.compile(
    r"<\s*(script|iframe|style)\b[^>]*>.*?<\s*/\s*\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_EVENT_ATTR_RE = re.compile(
    r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""",
    re.IGNORECASE,
)
_H1_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.MULTILINE)
_FALLBACK_RE = re.compile(
    r"^##\s+Fallback\s*$(.*?)(?=^##\s+|\Z)",
    re.MULTILINE | re.DOTALL | re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class GuideDraft:
    """One parsed guide, ready to be hashed and inserted."""

    slug: str
    title: str
    summary: str
    body: str
    fallback: str
    tags: tuple[str, ...]
    technologies: tuple[str, ...]
    environments: tuple[str, ...]
    applies_to: tuple[str, ...]
    baseline: Mapping[str, Any]
    checks: tuple[Mapping[str, Any], ...]
    safety: Mapping[str, Any]
    source_path: str
    source_url: str
    content_hash: str
    char_count: int

    def payload(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "title": self.title,
            "summary": self.summary,
            "body": self.body,
            "fallback": self.fallback,
            "tags": list(self.tags),
            "technologies": list(self.technologies),
            "environments": list(self.environments),
            "applies_to": list(self.applies_to),
            "baseline": dict(self.baseline),
            "checks": [dict(item) for item in self.checks],
        }


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A validated snapshot directory with parsed guides."""

    root: Path
    source: str
    commit: str
    upstream_url: str
    license: str
    notes: str
    declared_count: int
    manifest_hash: str
    guides: tuple[GuideDraft, ...]
    skipped: tuple[str, ...]
    warnings: tuple[str, ...]


def stable_json(value: Any) -> str:
    """Deterministic JSON used for content and manifest hashes."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_content_hash(payload: Mapping[str, Any]) -> str:
    subset = {key: payload[key] for key in CONTENT_HASH_KEYS}
    return hashlib.sha256(stable_json(subset).encode("utf-8")).hexdigest()


def compute_manifest_hash(guides: Iterable[GuideDraft]) -> str:
    lines = [f"{guide.slug}:{guide.content_hash}" for guide in sorted(guides, key=lambda g: g.slug)]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def clean_markdown(text: str) -> tuple[str, dict[str, int]]:
    """Strip dangerous markup outside fenced code blocks, leaving code untouched."""
    counts = {"script": 0, "iframe": 0, "style": 0, "event_attributes": 0, "code_blocks": 0}
    parts: list[str] = []
    position = 0
    for match in _FENCE_RE.finditer(text):
        parts.append(_clean_segment(text[position:match.start()], counts))
        parts.append(match.group(0))
        counts["code_blocks"] += 1
        position = match.end()
    parts.append(_clean_segment(text[position:], counts))
    return "".join(parts), counts


def _clean_segment(segment: str, counts: dict[str, int]) -> str:
    def _drop(match: re.Match[str]) -> str:
        counts[match.group(1).lower()] += 1
        return ""

    segment = _BLOCK_TAG_RE.sub(_drop, segment)
    segment, removed = _EVENT_ATTR_RE.subn("", segment)
    counts["event_attributes"] += removed
    return segment


def scan_injection(text: str) -> list[str]:
    return sorted(label for label, pattern in INJECTION_PATTERNS.items() if pattern.search(text))


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _as_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _as_checks(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    items: Sequence[Any] = value if isinstance(value, (list, tuple)) else [value]
    checks: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, Mapping):
            checks.append(dict(item))
        elif str(item).strip():
            checks.append({"id": str(item).strip()})
    return checks


def _split_front_matter(text: str) -> tuple[dict[str, Any] | None, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text
    try:
        return parse_front_matter(text)
    except SkillValidationError:
        return None, text


def _first_h1(body: str) -> str:
    match = _H1_RE.search(body)
    return match.group(1).strip() if match else ""


def _first_paragraph_after_h1(body: str) -> str:
    match = _H1_RE.search(body)
    rest = body[match.end():] if match else body
    paragraph: list[str] = []
    for raw in rest.splitlines():
        line = raw.strip()
        if not line:
            if paragraph:
                break
            continue
        if line.startswith("#"):
            if paragraph:
                break
            continue
        paragraph.append(line)
    return " ".join(paragraph).strip()


def _extract_fallback(body: str) -> str:
    match = _FALLBACK_RE.search(body)
    return match.group(1).strip() if match else ""


def _derive_tags(title: str, body: str) -> list[str]:
    headings = "\n".join(_HEADING_RE.findall(body))
    haystack = f"{title}\n{headings}".lower()
    hits = {
        tag
        for term, tag in TAG_TERMS.items()
        if re.search(rf"\b{re.escape(term)}\b", haystack)
    }
    return sorted(hits)


def _derive_technologies(body: str) -> list[str]:
    lower = body.lower()
    return [term for term in TECHNOLOGY_TERMS if re.search(rf"\b{re.escape(term)}\b", lower)]


def _derive_applies_to(technologies: Sequence[str]) -> list[str]:
    globs: list[str] = []
    for technology in technologies:
        for glob in TECHNOLOGY_GLOBS.get(technology, ()):
            if glob not in globs:
                globs.append(glob)
    return globs


def build_guide(path: Path, root: Path) -> GuideDraft | None:
    """Parse one guide, deriving metadata when front matter is missing."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    meta, body = _split_front_matter(raw)
    meta = meta or {}
    body = body.strip()
    if not body:
        return None

    slug = str(meta.get("name") or "").strip() or path.stem
    title = str(meta.get("title") or "").strip() or _first_h1(body) or slug
    summary = str(meta.get("description") or "").strip() or _first_paragraph_after_h1(body)
    tags = _as_list(meta.get("tags")) or _derive_tags(title, body)
    technologies = _as_list(meta.get("technologies")) or _derive_technologies(body)
    environments = _as_list(meta.get("environments"))
    applies_to = _as_list(meta.get("applies_to")) or _derive_applies_to(technologies)
    baseline = _as_mapping(meta.get("baseline"))
    fallback = str(meta.get("fallback") or "").strip() or _extract_fallback(body)
    checks = _as_checks(meta.get("checks"))

    cleaned_body, body_counts = clean_markdown(body)
    cleaned_fallback, fallback_counts = clean_markdown(fallback)
    stripped = {
        key: body_counts[key] + fallback_counts[key]
        for key in ("script", "iframe", "style", "event_attributes")
    }
    safety = {
        "injection_phrases": scan_injection(f"{body}\n{fallback}"),
        "stripped": stripped,
        "code_blocks": body_counts["code_blocks"] + fallback_counts["code_blocks"],
    }

    relative = path.relative_to(root).as_posix()
    tags = sorted({tag for tag in tags if tag})
    return _finalize_guide(
        slug=slug,
        title=title,
        summary=summary,
        body=cleaned_body,
        fallback=cleaned_fallback,
        tags=tags,
        technologies=technologies,
        environments=environments,
        applies_to=applies_to,
        baseline=baseline,
        checks=checks,
        safety=safety,
        source_path=relative,
        source_url="",
    )


def _finalize_guide(
    *,
    slug: str,
    title: str,
    summary: str,
    body: str,
    fallback: str,
    tags: Sequence[str],
    technologies: Sequence[str],
    environments: Sequence[str],
    applies_to: Sequence[str],
    baseline: Mapping[str, Any],
    checks: Sequence[Mapping[str, Any]],
    safety: Mapping[str, Any],
    source_path: str,
    source_url: str,
) -> GuideDraft:
    payload = {
        "slug": slug,
        "title": title,
        "summary": summary,
        "body": body,
        "fallback": fallback,
        "tags": list(tags),
        "technologies": list(technologies),
        "environments": list(environments),
        "applies_to": list(applies_to),
        "baseline": dict(baseline),
        "checks": [dict(item) for item in checks],
    }
    return GuideDraft(
        slug=slug,
        title=title,
        summary=summary,
        body=body,
        fallback=fallback,
        tags=tuple(tags),
        technologies=tuple(technologies),
        environments=tuple(environments),
        applies_to=tuple(applies_to),
        baseline=dict(baseline),
        checks=tuple(dict(item) for item in checks),
        safety=dict(safety),
        source_path=source_path,
        source_url=source_url,
        content_hash=compute_content_hash(payload),
        char_count=len(body),
    )


def source_identifier(repository: str) -> str:
    """``https://github.com/GoogleChrome/modern-web-guidance`` -> owner/repo."""
    text = repository.strip()
    if not text:
        return DEFAULT_SOURCE_NAME
    text = re.sub(r"^[a-z]+://", "", text).rstrip("/")
    if text.endswith(".git"):
        text = text[:-4]
    parts = [part for part in text.split("/") if part]
    if len(parts) >= 3 and "." in parts[0]:
        parts = parts[1:]
    return "/".join(parts[:2]) or DEFAULT_SOURCE_NAME


def _fail(message: str) -> None:
    print(f"import_web_guidance: {message}", file=sys.stderr)
    raise SystemExit(2)


def load_snapshot(root: str | Path, allow_partial: bool = False) -> Snapshot:
    """Validate the snapshot directory and parse every guide.

    Raises ``SystemExit(2)`` when the layout is unusable, unless ``allow_partial``
    is set; a partial import is then recorded in the release ``notes``.
    """
    root = Path(root)
    if not root.is_absolute():
        root = Path.cwd() / root
    if not root.is_dir():
        _fail(f"snapshot directory not found: {root}")
    for name in ("SOURCE.json", "LICENSE", "NOTICE"):
        if not (root / name).is_file():
            _fail(f"missing {name} in {root}")
    guides_dir = root / "guides"
    if not guides_dir.is_dir():
        _fail(f"missing guides/ in {root}")

    try:
        metadata = json.loads((root / "SOURCE.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        _fail(f"unreadable SOURCE.json: {error}")
    if not isinstance(metadata, dict):
        _fail("SOURCE.json must hold a JSON object")

    repository = str(metadata.get("repository") or "").strip()
    commit = str(metadata.get("commit") or "").strip()
    license_name = str(metadata.get("license") or "Apache-2.0").strip() or "Apache-2.0"
    declared = int(metadata.get("guide_count") or 0)
    notes = str(metadata.get("notes") or "").strip()
    # 上游把指南放在 guides/<category>/ 下；prefix 用来把快照内相对路径还原成
    # 仓库真实路径，保证 source_url 指回上游原文。
    upstream_prefix = str(metadata.get("upstream_path_prefix") or "").strip().strip("/")

    files = sorted(guides_dir.rglob("*.md"))
    guides: list[GuideDraft] = []
    skipped: list[str] = []
    seen_slugs: dict[str, str] = {}
    for path in files:
        draft = build_guide(path, root)
        relative = path.relative_to(root).as_posix()
        if draft is None:
            skipped.append(relative)
            continue
        # slug 冲突会让 UNIQUE(release_id, slug) 失败，必须在写库前显式拒绝。
        previous = seen_slugs.get(draft.slug)
        if previous is not None:
            _fail(f"duplicate slug '{draft.slug}' in {previous} and {relative}")
        seen_slugs[draft.slug] = relative
        upstream_path = f"{upstream_prefix}/{relative}" if upstream_prefix else relative
        source_url = (
            f"{repository.rstrip('/')}/blob/{commit}/{upstream_path}"
            if repository and commit
            else ""
        )
        guides.append(_replace_source_url(draft, source_url))

    parsed = len(guides)
    deviation = abs(parsed - declared) / declared if declared > 0 else 0.0
    partial = parsed == 0 or deviation > COUNT_DEVIATION_LIMIT
    if partial and not allow_partial:
        if parsed == 0:
            _fail(f"no parseable guides under {guides_dir}")
        _fail(
            f"parsed {parsed} guides but SOURCE.json declares {declared} "
            f"(> {COUNT_DEVIATION_LIMIT:.0%} deviation); rerun with --allow-partial"
        )
    if partial:
        note = f"partial import: parsed {parsed} of declared {declared} guide(s)"
        notes = f"{notes} {note}".strip() if notes else note

    warnings = [f"skipped unparseable guide: {name}" for name in skipped]
    return Snapshot(
        root=root,
        source=source_identifier(repository),
        commit=commit,
        upstream_url=repository,
        license=license_name,
        notes=notes,
        declared_count=declared,
        manifest_hash=compute_manifest_hash(guides),
        guides=tuple(sorted(guides, key=lambda guide: guide.slug)),
        skipped=tuple(skipped),
        warnings=tuple(warnings),
    )


def _replace_source_url(guide: GuideDraft, source_url: str) -> GuideDraft:
    return GuideDraft(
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
        source_url=source_url,
        content_hash=guide.content_hash,
        char_count=guide.char_count,
    )


def diff_guides(previous: Mapping[str, str], current: Mapping[str, str]) -> dict[str, list[str]]:
    """Compare slug -> content_hash maps between two releases."""
    previous_slugs, current_slugs = set(previous), set(current)
    shared = previous_slugs & current_slugs
    return {
        "added": sorted(current_slugs - previous_slugs),
        "removed": sorted(previous_slugs - current_slugs),
        "changed": sorted(slug for slug in shared if previous[slug] != current[slug]),
        "unchanged": sorted(slug for slug in shared if previous[slug] == current[slug]),
    }


def _build_summary(
    snapshot: Snapshot,
    diff: Mapping[str, Sequence[str]],
    *,
    status: str,
    release_id: str | None,
    dry_run: bool,
) -> dict[str, Any]:
    return {
        "status": status,
        "dry_run": dry_run,
        "source": snapshot.source,
        "commit": snapshot.commit,
        "manifest_hash": snapshot.manifest_hash,
        "release_id": release_id,
        "guide_count": len(snapshot.guides),
        "declared_count": snapshot.declared_count,
        "counts": {key: len(diff[key]) for key in ("added", "removed", "changed", "unchanged")},
        "diff": {key: list(diff[key]) for key in ("added", "removed", "changed", "unchanged")},
        "skipped": list(snapshot.skipped),
        "warnings": list(snapshot.warnings),
        "notes": snapshot.notes,
    }


def import_snapshot(dsn: str | None, snapshot: Snapshot, dry_run: bool = False) -> dict[str, Any]:
    """Import a snapshot, returning a structured summary.

    Without a DSN a dry run reports every guide as ``added``; a real import
    requires a DSN. All writes happen in a single transaction.
    """
    current = {guide.slug: guide.content_hash for guide in snapshot.guides}

    if not dsn:
        if not dry_run:
            print(
                "import_web_guidance: --dsn or IPX_MIGRATION_DATABASE_URL is required "
                "for a real import",
                file=sys.stderr,
            )
            raise SystemExit(2)
        diff = diff_guides({}, current)
        return _build_summary(snapshot, diff, status="dry-run", release_id=None, dry_run=True)

    with connect(dsn, row_factory=dict_row) as connection:
        latest = connection.execute(
            "SELECT id, manifest_hash FROM guidance_releases "
            "WHERE source = %s ORDER BY imported_at DESC, id DESC LIMIT 1",
            (snapshot.source,),
        ).fetchone()
        previous: dict[str, str] = {}
        if latest is not None:
            rows = connection.execute(
                "SELECT slug, content_hash FROM guidance_guides WHERE release_id = %s",
                (latest["id"],),
            ).fetchall()
            previous = {row["slug"]: row["content_hash"] for row in rows}

        diff = diff_guides(previous, current)

        if latest is not None and latest["manifest_hash"] == snapshot.manifest_hash:
            return _build_summary(
                snapshot,
                diff,
                status="unchanged",
                release_id=str(latest["id"]),
                dry_run=dry_run,
            )

        if dry_run:
            return _build_summary(snapshot, diff, status="dry-run", release_id=None, dry_run=True)

        release_id = uuid.uuid4()
        connection.execute(
            "INSERT INTO guidance_releases("
            "id, source, upstream_commit, upstream_url, license, manifest_hash, "
            "guide_count, status, notes, imported_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, 'published', %s, 'cli')",
            (
                release_id,
                snapshot.source[:160],
                snapshot.commit[:64],
                snapshot.upstream_url[:500],
                snapshot.license[:40],
                snapshot.manifest_hash,
                len(snapshot.guides),
                snapshot.notes[:1000],
            ),
        )
        for guide in snapshot.guides:
            connection.execute(
                "INSERT INTO guidance_guides("
                "id, release_id, slug, title, summary, body_md, fallback_md, tags, "
                "technologies, environments, applies_to, baseline_json, checks_json, "
                "safety_json, source_path, source_url, content_hash, char_count) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    uuid.uuid4(),
                    release_id,
                    guide.slug[:160],
                    guide.title[:300],
                    guide.summary[:1000],
                    guide.body,
                    guide.fallback,
                    list(guide.tags),
                    list(guide.technologies),
                    list(guide.environments),
                    list(guide.applies_to),
                    Jsonb(dict(guide.baseline)),
                    Jsonb([dict(item) for item in guide.checks]),
                    Jsonb(dict(guide.safety)),
                    guide.source_path[:500],
                    guide.source_url[:1000],
                    guide.content_hash,
                    guide.char_count,
                ),
            )

    return _build_summary(
        snapshot, diff, status="imported", release_id=str(release_id), dry_run=False
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", default=DEFAULT_SOURCE, help="Snapshot directory")
    parser.add_argument(
        "--dsn",
        default=None,
        help="Management PostgreSQL DSN (defaults to IPX_MIGRATION_DATABASE_URL)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate and diff without writing")
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="Import even when guides/ is empty or the count deviates by more than 5%%",
    )
    args = parser.parse_args(argv)

    dsn = (args.dsn or os.getenv("IPX_MIGRATION_DATABASE_URL", "")).strip() or None
    snapshot = load_snapshot(args.source, allow_partial=args.allow_partial)
    summary = import_snapshot(dsn, snapshot, dry_run=args.dry_run)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Import legacy ``skills/*/SKILL.md`` folders into tenant skill rows.

Answers read skills only from PostgreSQL (``skill_definitions``); this script is
the one-time bridge for deployments that still keep prompt files on disk. It is
idempotent: an existing ``(tenant_id, name)`` row is left untouched, so running
it again never overwrites tenant edits.

    python scripts/import_skills.py --tenant <tenant-uuid>
    python scripts/import_skills.py                 # every tenant
"""
from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.api.database import connect, initialize, set_tenant_context  # noqa: E402


def parse_skill(path: Path) -> tuple[str, str, str] | None:
    """A ``---`` fenced ``key: value`` header plus the instruction body."""
    text = path.read_text(encoding="utf-8")
    name, description, body = path.parent.name, "", text
    if text.startswith("---"):
        _, _, rest = text.partition("---")
        meta_block, separator, remainder = rest.partition("\n---")
        if separator:
            meta: dict[str, str] = {}
            for line in meta_block.splitlines():
                key, sep, value = line.partition(":")
                if sep and key.strip():
                    meta[key.strip().lower()] = value.strip()
            name = (meta.get("name") or name).strip()
            description = meta.get("description", "").strip()
            body = remainder
    body = body.strip()
    if not name or not body:
        return None
    return name, description[:500], body[:20000]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default="skills", help="Directory holding <skill>/SKILL.md folders")
    parser.add_argument("--tenant", default=None, help="Only import for one tenant id")
    args = parser.parse_args()

    root = Path(args.dir)
    if not root.is_absolute():
        root = Path.cwd() / root
    files = sorted(root.glob("*/SKILL.md"))
    if not files:
        raise SystemExit(f"no SKILL.md under {root}")

    initialize()
    db = connect()
    try:
        if args.tenant:
            tenants = [args.tenant]
        else:
            tenants = [str(row["id"]) for row in db.execute("SELECT id FROM tenants ORDER BY created_at").fetchall()]
        imported = kept = 0
        for tenant_id in tenants:
            set_tenant_context(db, tenant_id)
            for path in files:
                parsed = parse_skill(path)
                if parsed is None:
                    print(f"skipped unreadable skill: {path}")
                    continue
                name, description, body = parsed
                inserted = db.execute(
                    "INSERT INTO skill_definitions(id,tenant_id,name,description,content) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,name) DO NOTHING RETURNING id",
                    (str(uuid.uuid4()), tenant_id, name, description, body),
                ).fetchone()
                imported += 1 if inserted else 0
                kept += 0 if inserted else 1
                db.commit()
        print(f"imported {imported} skill row(s), kept {kept} existing row(s)")
    finally:
        db.close()


if __name__ == "__main__":
    main()

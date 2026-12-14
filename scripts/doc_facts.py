#!/usr/bin/env python3
"""Current-state numbers the top-level docs quote, computed from the repository.

    python3 scripts/doc_facts.py            # print the facts as JSON
    python3 scripts/doc_facts.py --check    # fail when a doc still quotes old numbers

Why this exists: ``docs/architecture/overview.md`` said "Flyway V001–V046"
while the schema was at V151. Numbers that move with the code are generated
here and checked in CI instead of being typed by hand.

Only documents that describe the *current* state are checked. Dated snapshots
(``ipx-architecture-inventory.md``, the integration pack) record what was true
on their date and are deliberately left alone.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "deployments/postgres/migrations"
OVERVIEW = ROOT / "docs/architecture/overview.md"

MIGRATION_NAME = re.compile(r"^V(\d+)__")
CREATE_TABLE = re.compile(r"CREATE TABLE (?:IF NOT EXISTS )?([a-z_][a-z0-9_]*)", re.IGNORECASE)
SCHEMA_VERSION = re.compile(r"^REQUIRED_SCHEMA_VERSION\s*=\s*(\d+)", re.MULTILINE)
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}


def migration_versions() -> list[int]:
    versions = []
    for path in MIGRATIONS.glob("V*.sql"):
        match = MIGRATION_NAME.match(path.name)
        if match:
            versions.append(int(match.group(1)))
    return sorted(versions)


def facts() -> dict:
    versions = migration_versions()
    sql = "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(MIGRATIONS.glob("V*.sql"))
    )
    database_py = (ROOT / "services/api/database.py").read_text(encoding="utf-8")
    required = SCHEMA_VERSION.search(database_py)
    spec = json.loads((ROOT / "contracts/openapi/ipx-api-v1.json").read_text(encoding="utf-8"))
    operations = sum(
        len([method for method in item if method.lower() in HTTP_METHODS])
        for item in spec["paths"].values()
    )
    return {
        "migrations": len(versions),
        "max_migration": versions[-1],
        "required_schema_version": int(required.group(1)) if required else None,
        # Static count of CREATE TABLE statements; PL/pgSQL bodies may add a few.
        "tables": len({name.lower() for name in CREATE_TABLE.findall(sql)}),
        "openapi_paths": len(spec["paths"]),
        "openapi_operations": operations,
    }


def check(values: dict) -> list[str]:
    """Problems with the documents that describe the current state."""
    text = OVERVIEW.read_text(encoding="utf-8")
    latest = values["max_migration"]
    problems = []
    for needle in (f"V001–V{latest:03d}", f"Flyway V{latest}"):
        if needle not in text:
            problems.append(f"{OVERVIEW.relative_to(ROOT)} does not mention {needle!r}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fail when a document is stale")
    args = parser.parse_args()

    values = facts()
    if not args.check:
        print(json.dumps(values, ensure_ascii=False, indent=2))
        return 0
    problems = check(values)
    if problems:
        print("文档中的现状数字已过期：", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        print("运行 python3 scripts/doc_facts.py 查看当前数字并更新文档。", file=sys.stderr)
        return 1
    print(f"文档数字与代码一致（V{values['max_migration']}）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

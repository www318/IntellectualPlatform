"""The startup schema gate must track the newest Flyway migration.

``initialize()`` refuses to boot below ``REQUIRED_SCHEMA_VERSION``.  When that
constant lags behind the migrations, an old database passes the gate and then
fails later on a missing table, so the constant is bound to the migration
directory here instead of being maintained by hand.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON_MIGRATIONS = ROOT / "deployments/postgres/migrations"
JAVA_MIGRATIONS = ROOT / "services/identity-java/src/main/resources/db/migration"


def migration_versions(directory: Path) -> dict[int, str]:
    versions: dict[int, str] = {}
    for path in sorted(directory.glob("V*.sql")):
        match = re.match(r"V(\d+)__", path.name)
        if match:
            versions[int(match.group(1))] = path.name
    return versions


def required_schema_version() -> int:
    """Read the constant textually so the guard does not need a database driver."""
    source = (ROOT / "services/api/database.py").read_text(encoding="utf-8")
    match = re.search(r"^REQUIRED_SCHEMA_VERSION = (\d+)$", source, re.MULTILINE)
    if not match:
        raise AssertionError("REQUIRED_SCHEMA_VERSION is missing from services/api/database.py")
    return int(match.group(1))


def test_required_schema_version_matches_newest_migration() -> None:
    versions = migration_versions(PYTHON_MIGRATIONS)
    assert versions, "no Flyway migrations were found"
    newest = max(versions)
    assert required_schema_version() == newest, (
        f"REQUIRED_SCHEMA_VERSION must be {newest} to match {versions[newest]}; "
        "a lower value lets a stale database start and fail on a missing table"
    )


def test_java_migration_copies_match_python() -> None:
    python_names = {path.name for path in PYTHON_MIGRATIONS.glob("V*.sql")}
    java_names = {path.name for path in JAVA_MIGRATIONS.glob("V*.sql")}
    assert python_names == java_names, (
        "Java migration copies drifted from deployments/postgres/migrations: "
        f"missing in Java={sorted(python_names - java_names)}, "
        f"extra in Java={sorted(java_names - python_names)}"
    )

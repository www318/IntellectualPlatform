"""The startup schema gate must track the newest Flyway migration.

``initialize()`` refuses to boot below ``REQUIRED_SCHEMA_VERSION``.  When that
constant lags behind the migrations, an old database passes the gate and then
fails later on a missing table, so the constant is bound to the migration
directory here instead of being maintained by hand.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PYTHON_MIGRATIONS = ROOT / "deployments/postgres/migrations"
JAVA_MIGRATIONS = ROOT / "services/identity-java/src/main/resources/db/migration"


def migration_versions(directory: Path) -> dict[int, str]:
    versions: dict[int, str] = {}
    for path in directory.glob("V*.sql"):
        match = re.match(r"V(\d+)__", path.name)
        if match:
            versions[int(match.group(1))] = path.name
    return versions


def test_migrations_are_ordered_by_version_number():
    """A lexicographic sort is wrong at V100, and the loader must not use one.

    ``"V100__b.sql" < "V099__a.sql"`` because ``"1" < "9"``, so a string sort
    applies V100 before V099. Flyway orders by version number; a Python loader
    that does not would build a different schema than production runs.
    """
    from conftest import migration_files, migration_version

    names = ["V098__example.sql", "V100__example.sql", "V099__example.sql"]
    ordered = sorted(names, key=lambda name: int(re.match(r"V(\d+)__", name).group(1)))
    assert ordered == ["V098__example.sql", "V099__example.sql", "V100__example.sql"]

    # The real loader must agree, including past the V100 boundary.
    files = migration_files()
    versions = [migration_version(path) for path in files]
    assert versions == sorted(versions), "migration loader must sort by version number"
    assert migration_version(type("P", (), {"name": "V100__x.sql"})()) == 100
    with pytest.raises(ValueError):
        migration_version(type("P", (), {"name": "not-a-migration.sql"})())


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

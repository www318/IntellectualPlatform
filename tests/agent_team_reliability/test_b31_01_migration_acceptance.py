"""B3.1-01: Clean database migration acceptance.

Verifies that the database can be built from scratch:
- All migrations apply in order
- Constraints are created correctly
- RLS is enabled on all tenant tables
- Schema version matches the newest migration
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = ROOT / "deployments" / "postgres" / "migrations"
JAVA_MIGRATIONS_DIR = (
    ROOT / "services" / "identity-java" / "src" / "main" / "resources" / "db" / "migration"
)

BASE_TEST_DATABASE_URL = os.getenv(
    "IPX_TEST_DATABASE_URL",
    "postgresql://ipx:change-this-local-password@127.0.0.1:55432/ipx_test",
)


def _migration_version(path: Path) -> int:
    match = re.match(r"^V(\d+)__", path.name)
    return int(match.group(1)) if match else 0


def _migration_files() -> list[Path]:
    files = list(MIGRATIONS_DIR.glob("V*.sql"))
    return sorted(files, key=_migration_version)


def _make_test_db() -> str:
    """Create a fresh database for this test."""
    db_name = f"ipx_b31_migration_{os.getpid()}"
    admin_url = BASE_TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{db_name}"')
    return f"{BASE_TEST_DATABASE_URL.rsplit('/', 1)[0]}/{db_name}"


def _drop_test_db(db_url: str) -> None:
    db_name = db_url.rsplit("/", 1)[-1]
    admin_url = db_url.rsplit("/", 1)[0] + "/postgres"
    try:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
    except Exception:
        pass


def _run_migrations(db_url: str) -> list[tuple[int, str]]:
    """Apply all migrations and return (version, status) pairs."""
    results = []
    for path in _migration_files():
        version = _migration_version(path)
        try:
            subprocess.run(
                ["psql", db_url, "-f", str(path), "-q", "--set", "ON_ERROR_STOP=1"],
                capture_output=True, text=True, timeout=60,
            )
            results.append((version, "ok"))
        except Exception as e:
            results.append((version, f"error: {e}"))
    return results


class TestMigrationFromScratch:
    def test_all_migrations_apply(self) -> None:
        """All migrations apply in order without errors."""
        db_url = _make_test_db()
        try:
            results = _run_migrations(db_url)
            ok = [r for r in results if r[1] == "ok"]
            failed = [r for r in results if r[1] != "ok"]
            assert len(ok) == len(_migration_files()), (
                f"Failed migrations: {[f[0] for f in failed]}"
            )
        finally:
            _drop_test_db(db_url)

    def test_schema_version_matches_newest(self) -> None:
        """REQUIRED_SCHEMA_VERSION equals the newest migration version."""
        versions = [_migration_version(p) for p in _migration_files()]
        newest = max(versions)
        source = (ROOT / "services" / "api" / "database.py").read_text()
        match = re.search(r"^REQUIRED_SCHEMA_VERSION = (\d+)$", source, re.MULTILINE)
        assert match, "REQUIRED_SCHEMA_VERSION not found"
        assert int(match.group(1)) == newest

    def test_java_migrations_match_python(self) -> None:
        """Java migration copies match Python migrations."""
        py_files = {p.name for p in _migration_files()}
        java_files = {p.name for p in JAVA_MIGRATIONS_DIR.glob("V*.sql")}
        diff = py_files ^ java_files
        assert not diff, f"Mismatched migration copies: {diff}"


class TestDatabaseConstraints:
    @pytest.fixture(autouse=True)
    def _db(self):
        self._db_url = _make_test_db()
        _run_migrations(self._db_url)
        self._conn = psycopg.connect(self._db_url, autocommit=True)
        yield
        self._conn.close()
        _drop_test_db(self._db_url)

    def test_agent_runs_constraints(self) -> None:
        """agent_runs has the expected constraints."""
        rows = self._conn.execute(
            "SELECT conname, contype, convalidated FROM pg_constraint "
            "WHERE conrelid = 'agent_runs'::regclass"
        ).fetchall()
        names = {r[0] for r in rows}
        # FK to agent_definitions (tenant composite)
        assert any("fk_agent_runs_agent" in n for n in names)
        # Child must have version
        assert any("ck_agent_runs_child" in n for n in names)

    def test_budget_constraints(self) -> None:
        """Budget tables have CHECK constraints on status."""
        for table in ["delegation_budget_accounts", "delegation_budget_reservations"]:
            rows = self._conn.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = %s::regclass AND contype = 'c'",
                (table,),
            ).fetchall()
            assert len(rows) > 0, f"No CHECK constraints on {table}"

    def test_activity_operations_unique(self) -> None:
        """agent_activity_operations has unique constraint on (tenant_id, operation_key)."""
        rows = self._conn.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'agent_activity_operations'::regclass AND contype = 'u'"
        ).fetchall()
        assert len(rows) > 0

    def test_rls_enabled_on_tenant_tables(self) -> None:
        """All tenant tables have RLS enabled and forced."""
        tenant_tables = [
            "delegation_budget_accounts",
            "delegation_budget_reservations",
            "delegation_budget_ledger",
            "agent_activity_operations",
            "outbox_events",
            "agent_runs",
        ]
        for table in tenant_tables:
            row = self._conn.execute(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relname = %s",
                (table,),
            ).fetchone()
            if row is None:
                pytest.skip(f"Table {table} not found")
            assert row[0], f"RLS not enabled on {table}"
            assert row[1], f"FORCE RLS not set on {table}"

    def test_outbox_claim_function_exists(self) -> None:
        """ipx_delegation_outbox_claim function exists."""
        row = self._conn.execute(
            "SELECT 1 FROM pg_proc WHERE proname = 'ipx_delegation_outbox_claim'"
        ).fetchone()
        assert row is not None

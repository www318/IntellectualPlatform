"""The same SQL, run against both backends, must give the same answer.

The API talks to PostgreSQL and SQLite through one qmark-based adapter
(``services/api/database.py``). That adapter silently rewrites SQL, wraps JSON
parameters and emulates ``INSERT OR IGNORE``; none of it is covered when only
the SQLite default is exercised.

Run once for SQLite::

    pytest tests/test_backend_parity.py -q

and once for PostgreSQL::

    IPX_TEST_POSTGRES_URL=postgresql://ipx_app:***@localhost:55432/ipx_parity \
        pytest tests/test_backend_parity.py -q

The PostgreSQL case asserts :func:`sqlite_enabled` is false, i.e. the SQLite
branch really is disabled once ``IPX_DATABASE_URL`` is configured.

Every test builds its own tenant (a UUID), so the PostgreSQL database never has
to be recreated between runs.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime

import pytest

from services.api import database

PG_URL = os.getenv("IPX_TEST_POSTGRES_URL", "").strip()


@pytest.fixture(params=["sqlite"] + (["postgres"] if PG_URL else []))
def backend(request, tmp_path, monkeypatch):
    """Point the adapter at one backend and hand back an open connection."""
    name = request.param
    if name == "postgres":
        monkeypatch.setattr(database, "DATABASE_URL", PG_URL)
        monkeypatch.setattr(database, "DB_PATH", "")
    else:
        monkeypatch.setattr(database, "DATABASE_URL", "")
        monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "parity.db"))
        database.initialize()

    tenant_id = str(uuid.uuid4())
    user_id = str(uuid.uuid4())
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, f"parity-{name}", tenant_id))
    database.set_tenant_context(db, tenant_id)
    db.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'hash')",
        (user_id, tenant_id, "parity@example.test", "Parity"),
    )
    db.commit()
    try:
        yield name, db, tenant_id
    finally:
        # V001 declares several tenant foreign keys without ON DELETE CASCADE.
        children = (
            "feishu_chat_bindings", "workflow_definition_versions", "workflow_definitions",
            "tool_definitions", "audit_logs", "knowledge_bases", "roles", "users",
        )
        try:
            database.set_tenant_context(db, tenant_id)
            for table in children:
                if table == "workflow_definition_versions":
                    db.execute(
                        "DELETE FROM workflow_definition_versions WHERE tenant_id=?", (tenant_id,)
                    )
                else:
                    db.execute(f"DELETE FROM {table} WHERE tenant_id=?", (tenant_id,))
            db.execute("DELETE FROM tenants WHERE id=?", (tenant_id,))
            db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()


def _created_by(db, tenant_id):
    return db.execute("SELECT id FROM users WHERE tenant_id=?", (tenant_id,)).fetchone()["id"]


def test_the_backend_is_what_the_url_says(backend):
    name, _, _ = backend
    assert database.backend_name() in {"sqlite", "postgres", "postgresql"}
    assert database.sqlite_enabled() is (name == "sqlite")
    assert database.is_postgres() is (name == "postgres")


def test_insert_or_ignore_is_idempotent(backend):
    """SQLite's INSERT OR IGNORE becomes ON CONFLICT DO NOTHING on PostgreSQL."""
    _, db, tenant_id = backend
    for index in range(3):
        db.execute(
            "INSERT OR IGNORE INTO roles(id,tenant_id,name) VALUES(?,?,?)",
            (str(uuid.uuid4()), tenant_id, "admin"),
        )
    db.commit()
    assert db.execute("SELECT COUNT(*) FROM roles WHERE tenant_id=?", (tenant_id,)).fetchone()[0] == 1


def test_upsert_keeps_one_row_and_applies_the_update(backend):
    _, db, tenant_id = backend
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    created_by = _created_by(db, tenant_id)
    for kb_id, title in ((first, "Handbook"), (second, "Policies")):
        db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,?,?)",
            (kb_id, tenant_id, title, created_by),
        )
    for kb_id in (first, second):
        db.execute(
            "INSERT INTO feishu_chat_bindings(id,tenant_id,chat_id,knowledge_base_id,enabled) "
            "VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,chat_id) DO UPDATE "
            "SET knowledge_base_id=excluded.knowledge_base_id,enabled=excluded.enabled",
            (str(uuid.uuid4()), tenant_id, "chat-1", kb_id, True),
        )
    db.commit()
    rows = db.execute(
        "SELECT knowledge_base_id,enabled FROM feishu_chat_bindings WHERE tenant_id=? AND chat_id=?",
        (tenant_id, "chat-1"),
    ).fetchall()
    assert len(rows) == 1
    # PostgreSQL returns uuid.UUID here; the API compares ids as strings.
    assert str(rows[0]["knowledge_base_id"]) == second
    assert bool(rows[0]["enabled"]) is True


def test_json_object_roundtrip(backend):
    """``details`` is JSONB on PostgreSQL and TEXT on SQLite."""
    _, db, tenant_id = backend
    details = {"action": "create", "name": "研发部", "nested": {"ok": True, "n": 7}}
    db.execute(
        "INSERT INTO audit_logs(id,tenant_id,action,resource_type,resource_id,details) VALUES(?,?,?,?,?,?)",
        (str(uuid.uuid4()), tenant_id, "create", "organization", "org-1",
         json.dumps(details, ensure_ascii=False)),
    )
    db.commit()
    stored = db.execute("SELECT details FROM audit_logs WHERE tenant_id=?", (tenant_id,)).fetchone()["details"]
    assert (json.loads(stored) if isinstance(stored, str) else stored) == details


def test_json_schema_roundtrip(backend):
    """Tool input schemas are stored as JSON and read back as dicts."""
    _, db, tenant_id = backend
    schema = {
        "type": "object",
        "properties": {"customer_id": {"type": "string"}},
        "required": ["customer_id"],
        "additionalProperties": False,
    }
    db.execute(
        "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport) "
        "VALUES(?,?,'crm_lookup','1.0.0','Look up a customer',?,'builtin')",
        (str(uuid.uuid4()), tenant_id, json.dumps(schema)),
    )
    db.commit()
    stored = db.execute(
        "SELECT input_schema_json FROM tool_definitions WHERE tenant_id=?", (tenant_id,)
    ).fetchone()["input_schema_json"]
    assert (json.loads(stored) if isinstance(stored, str) else stored) == schema


def test_conditional_update_reports_rowcount_once(backend):
    """The approval gate relies on ``rowcount`` to claim a row exactly once."""
    _, db, tenant_id = backend
    definition_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO workflow_definitions(id,tenant_id,name,active_version) VALUES(?,?,'flow',0)",
        (definition_id, tenant_id),
    )
    db.commit()

    def claim() -> int:
        changed = db.execute(
            "UPDATE workflow_definitions SET active_version=active_version+1 WHERE id=? AND active_version=0",
            (definition_id,),
        ).rowcount
        db.commit()
        return changed

    assert claim() == 1
    assert claim() == 0
    assert db.execute(
        "SELECT active_version FROM workflow_definitions WHERE id=?", (definition_id,)
    ).fetchone()["active_version"] == 1


def test_max_aggregate_returns_none_then_int(backend):
    """``SELECT MAX(version)`` drives the retention version of an upload."""
    _, db, tenant_id = backend
    definition_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO workflow_definitions(id,tenant_id,name) VALUES(?,?,'versioned')",
        (definition_id, tenant_id),
    )
    db.commit()
    empty = db.execute(
        "SELECT MAX(version) FROM workflow_definition_versions WHERE tenant_id=? AND workflow_id=?",
        (tenant_id, definition_id),
    ).fetchone()[0]
    assert empty is None
    for version in (1, 2, 3):
        db.execute(
            "INSERT INTO workflow_definition_versions(id,tenant_id,workflow_id,version,definition_json,definition_sha256) "
            "VALUES(?,?,?,?,?,'" + "a" * 64 + "')",
            (str(uuid.uuid4()), tenant_id, definition_id, version, json.dumps({"v": version})),
        )
    db.commit()
    highest = db.execute(
        "SELECT MAX(version) FROM workflow_definition_versions WHERE tenant_id=? AND workflow_id=?",
        (tenant_id, definition_id),
    ).fetchone()[0]
    assert highest == 3
    assert (highest or 0) + 1 == 4


def test_row_supports_both_column_styles(backend):
    """Legacy code mixes ``row[0]`` and ``row["id"]``."""
    name, db, tenant_id = backend
    row = db.execute("SELECT id,name FROM tenants WHERE id=?", (tenant_id,)).fetchone()
    assert str(row[0]) == tenant_id
    assert str(row["id"]) == tenant_id
    assert row[1] == f"parity-{name}"


def test_created_at_default_is_utc_aware(backend):
    _, db, tenant_id = backend
    from services.api.routers.common import db_datetime

    row = db.execute("SELECT created_at FROM tenants WHERE id=?", (tenant_id,)).fetchone()
    parsed = db_datetime(row["created_at"])
    assert isinstance(parsed, datetime)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == UTC.utcoffset(parsed)


def test_rollback_discards_the_write(backend):
    _, db, tenant_id = backend
    db.execute(
        "INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'rollback-me')",
        (str(uuid.uuid4()), tenant_id),
    )
    db.rollback()
    assert db.execute(
        "SELECT COUNT(*) FROM roles WHERE tenant_id=? AND name='rollback-me'", (tenant_id,)
    ).fetchone()[0] == 0


def test_question_marks_inside_literals_are_not_parameters(backend):
    """A naive qmark rewrite would corrupt a literal that contains '?'."""
    _, db, tenant_id = backend
    db.execute(
        "INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'why? really')",
        (str(uuid.uuid4()), tenant_id),
    )
    db.commit()
    assert db.execute(
        "SELECT name FROM roles WHERE tenant_id=? AND name='why? really'", (tenant_id,)
    ).fetchone()["name"] == "why? really"


def test_explicit_tenant_filter_isolates_rows(backend):
    """Application queries always carry tenant_id, on both backends."""
    _, db, tenant_id = backend
    other_tenant = str(uuid.uuid4())
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (other_tenant, "other", other_tenant))
    database.set_tenant_context(db, other_tenant)
    db.execute(
        "INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'foreign')",
        (str(uuid.uuid4()), other_tenant),
    )
    db.commit()
    database.set_tenant_context(db, tenant_id)
    visible = db.execute(
        "SELECT COUNT(*) FROM roles WHERE tenant_id=?", (tenant_id,)
    ).fetchone()[0]
    assert visible == 0
    database.set_tenant_context(db, other_tenant)
    db.execute("DELETE FROM roles WHERE tenant_id=?", (other_tenant,))
    db.execute("DELETE FROM tenants WHERE id=?", (other_tenant,))
    db.commit()
    database.set_tenant_context(db, tenant_id)


def test_unfiltered_read_is_only_isolated_on_postgres(backend):
    """Documented divergence: SQLite has no RLS, PostgreSQL does.

    This is the reason PostgreSQL is the only supported multi-tenant backend;
    the test states the difference instead of pretending the backends match.
    """
    name, db, tenant_id = backend
    other_tenant = str(uuid.uuid4())
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (other_tenant, "intruder", other_tenant))
    database.set_tenant_context(db, other_tenant)
    db.execute(
        "INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'leaked')",
        (str(uuid.uuid4()), other_tenant),
    )
    db.commit()

    database.set_tenant_context(db, tenant_id)
    unfiltered = db.execute("SELECT COUNT(*) FROM roles WHERE name='leaked'").fetchone()[0]
    if name == "postgres":
        assert unfiltered == 0, "RLS must hide another tenant's row"
    else:
        assert unfiltered == 1, "SQLite has no RLS; the tenant filter is the only guard"

    database.set_tenant_context(db, other_tenant)
    db.execute("DELETE FROM roles WHERE tenant_id=?", (other_tenant,))
    db.execute("DELETE FROM tenants WHERE id=?", (other_tenant,))
    db.commit()
    database.set_tenant_context(db, tenant_id)


def test_native_column_types_differ_between_backends(backend):
    """Documented divergence: PostgreSQL returns native UUID types.

    Code that compares a ``row["id"]`` value with the string identity from the
    JWT is only correct on SQLite, where every column is text. The API wraps ids
    in ``str()`` at the boundaries; this test pins down what the adapter
    actually returns so a regression is visible.
    """
    name, db, tenant_id = backend
    row = db.execute("SELECT id FROM tenants WHERE id=?", (tenant_id,)).fetchone()
    if name == "postgres":
        assert not isinstance(row["id"], str), "psycopg returns uuid.UUID, not str"
        assert str(row["id"]) == tenant_id
    else:
        assert isinstance(row["id"], str)

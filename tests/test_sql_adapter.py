"""Behaviour of the driver shim every service query relies on.

Service SQL uses ``?`` placeholders and may pass ``dict``/``list`` values for
jsonb columns; ``services/api/database.py`` translates both so no query has to
know about psycopg. These tests pin that contract down against a real
PostgreSQL database.
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest

from services.api import database


@pytest.fixture
def tenant(db_rows):
    tenant_id = str(uuid.uuid4())
    user_id = str(uuid.uuid4())
    db_rows.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, "adapter", tenant_id))
    database.set_tenant_context(db_rows, tenant_id)
    db_rows.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'hash')",
        (user_id, tenant_id, "adapter@example.test", "Adapter"),
    )
    db_rows.commit()
    return tenant_id


def test_question_marks_become_parameters_but_not_inside_literals(tenant):
    db = database.connect(tenant)
    try:
        db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'why? really')", (str(uuid.uuid4()), tenant))
        db.commit()
        row = db.execute("SELECT name FROM roles WHERE tenant_id=? AND name='why? really'", (tenant,)).fetchone()
        assert row["name"] == "why? really"
    finally:
        db.close()


def test_percent_signs_survive_parameter_translation(tenant):
    db = database.connect(tenant)
    try:
        db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'100% done')", (str(uuid.uuid4()), tenant))
        db.commit()
        row = db.execute("SELECT name FROM roles WHERE tenant_id=? AND name LIKE '%100%%'", (tenant,)).fetchone()
        assert row["name"] == "100% done"
    finally:
        db.close()


def test_json_documents_roundtrip_as_objects(tenant):
    db = database.connect(tenant)
    try:
        details = {"action": "create", "name": "研发部", "nested": {"ok": True, "n": 7}}
        # A JSON string (the historical call style) and a plain dict must both work.
        db.execute(
            "INSERT INTO audit_logs(id,tenant_id,action,resource_type,resource_id,details) VALUES(?,?,?,?,?,?)",
            (str(uuid.uuid4()), tenant, "create", "organization", "org-1", json.dumps(details, ensure_ascii=False)),
        )
        db.execute(
            "INSERT INTO audit_logs(id,tenant_id,action,resource_type,resource_id,details) VALUES(?,?,?,?,?,?)",
            (str(uuid.uuid4()), tenant, "create", "organization", "org-2", details),
        )
        db.commit()
        stored = [row["details"] for row in db.execute("SELECT details FROM audit_logs WHERE tenant_id=?", (tenant,)).fetchall()]
        # JSON columns are read back as text, the contract the API parses with json.loads.
        assert all((json.loads(value) if isinstance(value, str) else value) == details for value in stored)
    finally:
        db.close()


def test_row_supports_both_column_styles(tenant):
    db = database.connect(tenant)
    try:
        row = db.execute("SELECT id,name FROM tenants WHERE id=?", (tenant,)).fetchone()
        assert str(row[0]) == tenant
        assert str(row["id"]) == tenant
        assert row[1] == "adapter"
    finally:
        db.close()


def test_conditional_update_reports_rowcount_once(tenant):
    db = database.connect(tenant)
    try:
        definition_id = str(uuid.uuid4())
        db.execute("INSERT INTO workflow_definitions(id,tenant_id,name,active_version) VALUES(?,?,'flow',0)", (definition_id, tenant))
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
    finally:
        db.close()


def test_max_aggregate_returns_none_then_int(tenant):
    db = database.connect(tenant)
    try:
        definition_id = str(uuid.uuid4())
        db.execute("INSERT INTO workflow_definitions(id,tenant_id,name) VALUES(?,?,'versioned')", (definition_id, tenant))
        db.commit()
        assert db.execute(
            "SELECT MAX(version) FROM workflow_definition_versions WHERE tenant_id=? AND workflow_id=?",
            (tenant, definition_id),
        ).fetchone()[0] is None
        for version in (1, 2, 3):
            db.execute(
                "INSERT INTO workflow_definition_versions(id,tenant_id,workflow_id,version,definition_json,definition_sha256) "
                "VALUES(?,?,?,?,?,?)",
                (str(uuid.uuid4()), tenant, definition_id, version, json.dumps({"v": version}), "a" * 64),
            )
        db.commit()
        highest = db.execute(
            "SELECT MAX(version) FROM workflow_definition_versions WHERE tenant_id=? AND workflow_id=?",
            (tenant, definition_id),
        ).fetchone()[0]
        assert highest == 3
    finally:
        db.close()


def test_created_at_default_is_utc_aware(tenant):
    from services.api.routers.common import db_datetime

    db = database.connect(tenant)
    try:
        row = db.execute("SELECT created_at FROM tenants WHERE id=?", (tenant,)).fetchone()
        parsed = db_datetime(row["created_at"])
        assert isinstance(parsed, datetime)
        assert parsed.utcoffset() == UTC.utcoffset(parsed)
    finally:
        db.close()


def test_rollback_discards_the_write(tenant):
    db = database.connect(tenant)
    try:
        db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'rollback-me')", (str(uuid.uuid4()), tenant))
        db.rollback()
        assert db.execute(
            "SELECT COUNT(*) FROM roles WHERE tenant_id=? AND name='rollback-me'", (tenant,)
        ).fetchone()[0] == 0
    finally:
        db.close()


def test_tenant_context_hides_another_tenants_rows(tenant):
    """RLS, not application filters, is the isolation guarantee.

    The suite connects as the database owner (which bypasses RLS to arrange
    data), so this assertion runs through the non-superuser runtime role.
    """
    from conftest import runtime_connection

    db = database.connect(tenant)
    try:
        other = str(uuid.uuid4())
        db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (other, "intruder", other))
        database.set_tenant_context(db, other)
        db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'leaked')", (str(uuid.uuid4()), other))
        db.commit()
    finally:
        db.close()

    with runtime_connection() as runtime:
        runtime.execute("SELECT set_config('app.tenant_id', %s, false)", (tenant,))
        runtime.commit()
        assert runtime.execute("SELECT COUNT(*) FROM roles WHERE name='leaked'").fetchone()[0] == 0
        runtime.execute("SELECT set_config('app.tenant_id', %s, false)", (other,))
        runtime.commit()
        assert runtime.execute("SELECT COUNT(*) FROM roles WHERE name='leaked'").fetchone()[0] == 1


def test_initialize_rejects_a_database_without_migrations(monkeypatch):
    from conftest import TEST_DATABASE_URL

    # 使用测试集群自身的地址，而不是硬编码端口：CI 与本地映射不同，
    # 但「没有迁移记录的库必须拒绝」这条契约与端口无关。
    admin_url = TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres"
    monkeypatch.setenv("IPX_DATABASE_URL", admin_url)
    with pytest.raises(RuntimeError):
        database.initialize()


def test_missing_database_url_is_a_configuration_error(monkeypatch):
    monkeypatch.delenv("IPX_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="IPX_DATABASE_URL"):
        database.database_url()

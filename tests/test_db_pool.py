"""P1-1：``connect()`` 的进程级连接池。

覆盖四条契约：归还后不残留租户上下文、归还后复用同一条后端连接、``with`` 块
异常时回滚并归还、池耗尽时按 ``IPX_DB_POOL_TIMEOUT`` 快速失败。需要真实
PostgreSQL；``tests/conftest.py`` 会建库、跑迁移并把 ``IPX_DATABASE_URL`` 指过去。
"""
from __future__ import annotations

import gc
import json
import time
import uuid

import psycopg
import pytest
from psycopg.pq import TransactionStatus
from psycopg_pool import PoolTimeout

from services.api import database


@pytest.fixture
def pool(monkeypatch):
    """Drop the process-wide pool around a test so its sizing takes effect.

    The pool is a per-process singleton built on the first ``connect()``, so
    environment overrides only reach a pool created inside the test.
    """
    database._close_pools()
    yield monkeypatch
    database._close_pools()


def _tenant_setting(db) -> str | None:
    return db.execute("SELECT current_setting('app.tenant_id', true) AS tenant").fetchone()["tenant"]


def _backend_pid(db) -> int:
    return db.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]


def test_close_returns_the_connection_without_its_tenant_context(pool):
    """A session-level ``set_config`` must not reach the next caller."""
    tenant_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    assert _tenant_setting(db) == tenant_id
    backend = _backend_pid(db)
    db.close()

    db = database.connect()
    try:
        # Same backend: it is the pool reset that cleared the context, not a new session.
        assert _backend_pid(db) == backend
        assert _tenant_setting(db) in (None, "")
    finally:
        db.close()


def test_leaving_a_with_block_returns_the_connection_without_its_tenant_context(pool):
    tenant_id = str(uuid.uuid4())
    with database.connect(tenant_id) as db:
        assert _tenant_setting(db) == tenant_id
        backend = _backend_pid(db)

    with database.connect() as db:
        assert _backend_pid(db) == backend
        assert _tenant_setting(db) in (None, "")


def test_returned_connection_is_reused(pool):
    first = database.connect()
    backend = _backend_pid(first)
    first.close()

    for _ in range(3):
        db = database.connect()
        assert _backend_pid(db) == backend
        db.close()


def test_returned_connection_does_not_keep_a_role_switch(pool):
    """``SET ROLE`` is session scoped too: it must not reach the next caller."""
    with database.connect() as db:
        db.execute("SET ROLE ipx_app")
        db.commit()
        assert db.execute("SELECT current_user AS name").fetchone()["name"] == "ipx_app"

    with database.connect() as db:
        assert db.execute("SELECT current_user AS name").fetchone()["name"] == "ipx"


def test_exception_inside_a_with_block_rolls_back_and_returns_the_connection(pool):
    tenant_id = str(uuid.uuid4())
    with pytest.raises(RuntimeError):
        with database.connect(tenant_id) as db:
            backend = _backend_pid(db)
            db.execute(
                "INSERT INTO tenants(id,name,slug) VALUES(?,?,?)",
                (tenant_id, "rolled back", f"t-{tenant_id}"),
            )
            raise RuntimeError("boom")

    with database.connect() as db:
        # IDLE before the first statement: the failed transaction was rolled back, not left open.
        assert db.info.transaction_status == TransactionStatus.IDLE
        assert _backend_pid(db) == backend
        assert db.execute("SELECT COUNT(*) AS c FROM tenants WHERE id=?", (tenant_id,)).fetchone()["c"] == 0

    # Control: the same insert does become visible when the block ends normally.
    with database.connect(tenant_id) as db:
        db.execute(
            "INSERT INTO tenants(id,name,slug) VALUES(?,?,?)",
            (tenant_id, "committed", f"t-{tenant_id}"),
        )
    with database.connect() as db:
        assert db.execute("SELECT COUNT(*) AS c FROM tenants WHERE id=?", (tenant_id,)).fetchone()["c"] == 1


def test_exhausted_pool_fails_after_the_pool_timeout(pool):
    pool.setenv("IPX_DB_POOL_MAX", "2")
    pool.setenv("IPX_DB_POOL_TIMEOUT", "1")
    held = [database.connect(), database.connect()]
    try:
        started = time.monotonic()
        with pytest.raises(PoolTimeout):
            database.connect()
        elapsed = time.monotonic() - started
        # Waited about IPX_DB_POOL_TIMEOUT and gave up; it did not hang.
        assert 0.8 <= elapsed < 10.0
    finally:
        held[0].close()

    # A slot is free again: the failure was the limit, not a dead database.
    db = database.connect()
    db.close()
    held[1].close()


def test_forgotten_close_returns_the_connection_when_the_wrapper_is_collected(pool):
    pool.setenv("IPX_DB_POOL_MAX", "1")
    pool.setenv("IPX_DB_POOL_TIMEOUT", "2")
    db = database.connect()
    backend = _backend_pid(db)

    with pytest.warns(ResourceWarning):
        del db
        gc.collect()

    # The only slot is available again instead of being lost for the process lifetime.
    again = database.connect()
    assert _backend_pid(again) == backend
    again.close()


def test_returned_connection_cannot_be_used_again(pool):
    db = database.connect()
    db.close()
    db.close()
    with pytest.raises(psycopg.OperationalError):
        db.execute("SELECT 1")


def test_pooled_connection_keeps_the_adapter_behaviour(pool):
    with database.connect() as db:
        row = db.execute("SELECT '{\"a\": 1}'::jsonb AS doc").fetchone()
        assert isinstance(row["doc"], str)
        assert json.loads(row["doc"]) == {"a": 1}
        assert row[0] == row["doc"]


def test_connect_timeout_reaches_the_driver(pool):
    pool.setenv("IPX_DB_CONNECT_TIMEOUT", "7")
    with database.connect() as db:
        assert db.info.get_parameters()["connect_timeout"] == "7"


def test_pool_follows_the_configured_dsn(pool):
    from conftest import TEST_DATABASE_URL

    pool.setenv("IPX_DATABASE_URL", TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres")
    with database.connect() as db:
        assert db.execute("SELECT current_database() AS name").fetchone()["name"] == "postgres"


@pytest.mark.parametrize("settings", [
    {"IPX_DB_POOL_MAX": "abc"},
    {"IPX_DB_POOL_MAX": "0"},
    {"IPX_DB_POOL_MIN": "-1"},
    {"IPX_DB_POOL_MIN": "5", "IPX_DB_POOL_MAX": "2"},
    {"IPX_DB_POOL_TIMEOUT": "0"},
    {"IPX_DB_CONNECT_TIMEOUT": "0"},
])
def test_invalid_pool_settings_are_configuration_errors(pool, settings):
    for name, value in settings.items():
        pool.setenv(name, value)
    with pytest.raises(RuntimeError, match=next(iter(settings))):
        database.connect()

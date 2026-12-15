"""PostgreSQL access for every IPX Python service.

There is exactly one backend. Service SQL keeps ``?`` placeholders for
readability and :class:`_PostgresConnection` translates them for psycopg, so no
query has to know about the driver. Schema management belongs to the Flyway
migrations under ``deployments/postgres/migrations``; nothing is created or
altered at runtime. Connections are borrowed from a per-process
``psycopg_pool`` pool that is created on the first :func:`connect` call.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
import warnings
from typing import Iterator

import psycopg
from psycopg_pool import ConnectionPool
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb, set_json_loads
from psycopg.types.uuid import UUIDLoader

from fastapi import Request

logger = logging.getLogger(__name__)

#: Minimum Flyway version this code understands. ``initialize`` refuses to run
#: against an older schema instead of failing later on a missing column.
#: ``tests/test_schema_version.py`` asserts it equals the newest migration, so a
#: new migration fails the suite until this constant is raised with it.
REQUIRED_SCHEMA_VERSION = 156


def database_url() -> str:
    """The configured PostgreSQL DSN; there is no fallback database."""
    url = os.getenv("IPX_DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "IPX_DATABASE_URL must point at PostgreSQL; the SQLite fallback no longer exists"
        )
    if not url.startswith(("postgresql://", "postgres://")):
        raise RuntimeError("IPX_DATABASE_URL must be a postgresql:// URL")
    return url


class _HybridRow(dict):
    """Mapping row that also answers integer indexes (legacy ``row[0]``)."""

    def __getitem__(self, key):
        if isinstance(key, int):
            key = tuple(self.keys())[key]
        return super().__getitem__(key)


def _postgres_row(cursor):
    mapping_factory = dict_row(cursor)
    return lambda values: _HybridRow(mapping_factory(values)) if values is not None else None


class _TextUUIDLoader(UUIDLoader):
    """Load ``uuid`` columns as text.

    Service code (and JSON responses) treat identifiers as strings; returning
    ``uuid.UUID`` objects would leak into every payload that is serialised.
    """

    def load(self, data):
        return str(super().load(data))


psycopg.adapters.register_loader("uuid", _TextUUIDLoader)


def _to_pyformat(sql: str, has_parameters: bool) -> str:
    """Rewrite ``?`` placeholders to ``%s`` outside quoted literals.

    With parameters present psycopg consumes ``%`` sequences, so literal
    percent signs are doubled; without parameters the statement is sent as-is.
    """
    output: list[str] = []
    quote = None
    index = 0
    while index < len(sql):
        char = sql[index]
        if quote:
            output.append("%%" if has_parameters and char == "%" else char)
            if char == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    output.append(quote)
                    index += 1
                else:
                    quote = None
        elif char in ("'", '"'):
            quote = char
            output.append(char)
        elif char == "?":
            output.append("%s")
        elif char == "%" and has_parameters:
            output.append("%%")
        else:
            output.append(char)
        index += 1
    return "".join(output)


class _PostgresConnection:
    """DB-API compatibility layer so service SQL stays driver-agnostic.

    The wrapped connection is borrowed from the process pool, so ``close()``
    and ``__exit__`` give it back instead of disconnecting. Returning runs the
    pool's ``reset`` callback, which clears the session-scoped tenant context
    before any other caller can see it.
    """

    def __init__(self, connection, pool: ConnectionPool | None = None):
        self._connection = connection
        self._pool = pool

    def _borrowed(self):
        """The backend connection, or an error once it went back to the pool."""
        if self._connection is None:
            raise psycopg.OperationalError("the connection was already returned to the pool")
        return self._connection

    def execute(self, sql, parameters=()):
        connection = self._borrowed()
        values = tuple(_json_value(value) for value in parameters)
        return connection.execute(_to_pyformat(sql, bool(values)), values)

    def set_tenant_context(self, tenant_id: str) -> None:
        connection = self._borrowed()
        connection.execute("SELECT set_config('app.tenant_id', %s::text, false)", (str(tenant_id),))
        connection.commit()

    def close(self) -> None:
        """Return the connection to the pool; closing twice is harmless."""
        connection, self._connection = self._connection, None
        if connection is None:
            return
        pool, self._pool = self._pool, None
        if pool is None:
            connection.close()
        else:
            pool.putconn(connection)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        connection = self._connection
        if connection is None:
            return
        try:
            if exc_type is None:
                connection.commit()
            else:
                # psycopg keeps the original exception when the rollback fails too.
                try:
                    connection.rollback()
                except Exception as error:
                    logger.warning("error ignored in rollback on %s: %s", connection, error)
        finally:
            self.close()

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def __del__(self):
        # A wrapper collected without close() used to take its connection down
        # with it. Give it back to the pool instead, so a forgotten close
        # cannot occupy a pool slot for the life of the process.
        if getattr(self, "_connection", None) is None:
            return
        warnings.warn(
            "connection was deleted while still open. Please use 'with' or '.close()' "
            "to return it to the pool",
            ResourceWarning,
        )
        try:
            self.close()
        except Exception:
            pass


def _json_value(value):
    """Dict/list parameters are JSON documents for the jsonb columns."""
    if isinstance(value, (dict, list)) and not isinstance(value, Jsonb):
        return Jsonb(value)
    return value


def set_tenant_context(connection, tenant_id: str) -> None:
    connection.set_tenant_context(tenant_id)


def is_integrity_error(error: Exception) -> bool:
    return isinstance(error, psycopg.IntegrityError)


#: One pool per DSN per process, created on the first ``connect()`` call.
_POOL_LOCK = threading.Lock()
_POOLS: dict[str, ConnectionPool] = {}


def _env_number(name: str, default: int, *, integer: bool) -> int | float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw) if integer else float(raw)
    except ValueError:
        raise RuntimeError(f"{name} must be a number, got {raw!r}") from None


def _pool_settings() -> dict[str, int | float]:
    """Pool sizing from the environment; the defaults are documented in .env.example."""
    min_size = _env_number("IPX_DB_POOL_MIN", 0, integer=True)
    max_size = _env_number("IPX_DB_POOL_MAX", 10, integer=True)
    timeout = _env_number("IPX_DB_POOL_TIMEOUT", 10, integer=False)
    connect_timeout = _env_number("IPX_DB_CONNECT_TIMEOUT", 10, integer=True)
    if min_size < 0:
        raise RuntimeError("IPX_DB_POOL_MIN must be >= 0")
    if max_size < 1 or max_size < min_size:
        raise RuntimeError("IPX_DB_POOL_MAX must be >= 1 and >= IPX_DB_POOL_MIN")
    if timeout <= 0:
        raise RuntimeError("IPX_DB_POOL_TIMEOUT must be > 0")
    if connect_timeout < 1:
        raise RuntimeError("IPX_DB_CONNECT_TIMEOUT must be >= 1 (0 would mean no timeout)")
    return {
        "min_size": min_size,
        "max_size": max_size,
        "timeout": timeout,
        "connect_timeout": connect_timeout,
    }


def _configure_pooled_connection(connection) -> None:
    """Pool ``configure``: the adapter behaviour every connection used to be created with."""
    connection.row_factory = _postgres_row
    set_json_loads(lambda raw: raw.decode("utf-8") if isinstance(raw, bytes) else raw, connection)


def _reset_pooled_connection(connection) -> None:
    """Pool ``reset``: clear session state before the connection can be handed out again.

    ``set_config(..., false)`` is session scoped, so without this the tenant of
    one caller would still be in force for the next caller that sets none. The
    pool has already rolled back any open transaction before calling this.
    ``SET ROLE`` (used by the test suite's ``runtime_app_connection``) is
    session scoped too and must not outlive its checkout either.
    """
    connection.execute("RESET app.tenant_id; RESET ROLE")
    connection.commit()


def _get_pool() -> ConnectionPool:
    """The pool for the configured DSN, created on first use in this process."""
    url = database_url()
    with _POOL_LOCK:
        pool = _POOLS.get(url)
        if pool is None:
            settings = _pool_settings()
            # One ``SELECT 1`` per checkout. Without it, idle connections left
            # behind by a database restart are handed out and fail on the
            # caller's first statement; with it the pool discards them and
            # reconnects transparently. Set IPX_DB_POOL_CHECK=0 to skip it.
            check = (
                ConnectionPool.check_connection
                if os.getenv("IPX_DB_POOL_CHECK", "1").strip().lower() not in {"0", "false", "no", "off"}
                else None
            )
            pool = ConnectionPool(
                conninfo=url,
                min_size=settings["min_size"],
                max_size=settings["max_size"],
                timeout=settings["timeout"],
                kwargs={"connect_timeout": settings["connect_timeout"]},
                configure=_configure_pooled_connection,
                reset=_reset_pooled_connection,
                check=check,
                open=True,
            )
            _POOLS[url] = pool
        return pool


def _close_pools() -> None:
    """Close every pool of this process. Tests and graceful shutdown only."""
    with _POOL_LOCK:
        pools = list(_POOLS.values())
        _POOLS.clear()
    for pool in pools:
        pool.close()


def connect(tenant_id: str | None = None) -> _PostgresConnection:
    """Borrow a PostgreSQL connection from this process's pool.

    The pool is created on the first call in a process (never at import time)
    and needs no explicit close at exit. Every connection must be given back
    with ``close()`` or by leaving a ``with`` block; returning resets
    ``app.tenant_id``, so no tenant context survives a checkout.

    Sizing (``IPX_DB_POOL_MIN`` / ``IPX_DB_POOL_MAX``, default 0 / 10) has to
    leave room for long runs: ``execute_agent_run`` holds one main connection
    for the whole run and opens further short-lived connections meanwhile
    (lease checks, cancellation probes, event persistence), so the runs
    executing concurrently in one process must fit under the limit together
    with those short connections. When the pool is exhausted a checkout fails
    after ``IPX_DB_POOL_TIMEOUT`` seconds with ``psycopg_pool.PoolTimeout``
    instead of waiting forever. ``IPX_DB_CONNECT_TIMEOUT`` bounds the connect
    phase of each new backend connection. Every checkout first runs
    ``SELECT 1`` (``IPX_DB_POOL_CHECK=0`` turns that off), so a connection
    that a database restart left dead is replaced instead of failing on the
    caller's first statement.

    Not compatible with PgBouncer in transaction pooling mode: the tenant
    context is a session-level ``set_config``, which a transaction-pooled
    connection cannot keep reliably. Use session pooling, or first make the
    tenant context transaction level (``set_config(..., true)``) and keep every
    query inside that transaction.
    """
    pool = _get_pool()
    wrapped = _PostgresConnection(pool.getconn(), pool)
    if tenant_id:
        try:
            # Every service connection is short-lived. A session-scoped setting
            # keeps tenant RLS active across the route's explicit transaction
            # commits; the pool reset clears it when the connection goes back.
            wrapped.set_tenant_context(tenant_id)
        except BaseException:
            wrapped.close()
            raise
    return wrapped


def seed_agent_platform(db, tenant_id: str, user_id: str) -> str:
    """Seed a new tenant's default Agent platform from the single source in V153.

    The seed data (Knowledge Assistant, its tool definitions and default bindings,
    and the Web Engineering Guidance skill) is defined only in the migration
    function ``ipx_seed_agent_platform`` and is invoked here.  The function is a
    no-op when the tenant already has a Knowledge Assistant, so re-seeding never
    duplicates rows or overwrites administrator edits (including deleted bindings).
    Tool presets and the Browser QA Fix Loop team remain runtime-seeded below.
    """
    row = db.execute(
        "SELECT ipx_seed_agent_platform(?::uuid, ?::uuid) AS agent_id",
        (tenant_id, user_id),
    ).fetchone()
    agent_id = row["agent_id"]
    seed_builtin_agents(db, tenant_id, user_id)
    return str(agent_id)


def seed_builtin_agents(db, tenant_id: str, user_id: str) -> None:
    """Seed the role presets (read-only explorers plus an approval-gated coder).

    Idempotent by Agent name so a tenant can be re-seeded safely. Tools that the
    tenant does not have are skipped: a preset never invents a tool binding.
    """
    from services.agent_runtime.presets import BUILTIN_AGENT_PRESETS

    for preset in BUILTIN_AGENT_PRESETS:
        row = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? AND name=?",
            (tenant_id, preset.name),
        ).fetchone()
        if row is None:
            agent_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO agent_definitions(id,tenant_id,created_by,name,description,max_steps,"
                "system_prompt,is_builtin) VALUES(?,?,?,?,?,?,?,TRUE)",
                (
                    agent_id, tenant_id, user_id, preset.name, preset.description,
                    preset.max_steps, preset.system_prompt,
                ),
            )
        else:
            agent_id = row["id"]
        for name in preset.tools:
            tool = db.execute(
                "SELECT id FROM tool_definitions WHERE tenant_id=? AND name=? AND enabled=TRUE "
                "ORDER BY version DESC LIMIT 1",
                (tenant_id, name),
            ).fetchone()
            if tool is None:
                continue
            db.execute(
                "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) "
                "VALUES(?,?,?,?,TRUE,?) ON CONFLICT (agent_id,tool_id) DO NOTHING",
                (
                    str(uuid.uuid4()), tenant_id, agent_id, tool["id"],
                    name in preset.approval_tools,
                ),
            )
    seed_fix_loop_team(db, tenant_id)


def seed_fix_loop_team(db, tenant_id: str) -> None:
    """BRT-13：补种内置「Browser QA Fix Loop」Team（与 V150 同一语义）。

    成员齐备才建队：修复闭环端点要求 QA 与 Coder 两个成员同时在场。
    """
    from services.agent_runtime.presets import BROWSER_QA, WORKSPACE_CODER

    qa = db.execute(
        "SELECT id FROM agent_definitions WHERE tenant_id=? AND name=?",
        (tenant_id, BROWSER_QA.name),
    ).fetchone()
    coder = db.execute(
        "SELECT id FROM agent_definitions WHERE tenant_id=? AND name=?",
        (tenant_id, WORKSPACE_CODER.name),
    ).fetchone()
    if qa is None or coder is None:
        return
    team_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_teams(id,tenant_id,name,description,supervisor_agent_id,max_parallel,max_tasks) "
        "VALUES(?,?,?,?,?,1,2) ON CONFLICT (tenant_id,name) DO NOTHING",
        (
            team_id, tenant_id, "Browser QA Fix Loop",
            "Browser QA verdict driven fix loop: Workspace Coder repairs the failed checks "
            "with per-call approvals, then Browser QA re-verifies in the real browser and "
            "links the result back to the source run.",
            qa["id"],
        ),
    )
    row = db.execute(
        "SELECT id FROM agent_teams WHERE tenant_id=? AND name=?",
        (tenant_id, "Browser QA Fix Loop"),
    ).fetchone()
    for ordinal, (agent_id, role) in enumerate(
        ((qa["id"], "supervisor"), (coder["id"], "member"))
    ):
        db.execute(
            "INSERT INTO agent_team_members(id,tenant_id,team_id,agent_id,role,ordinal) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT (team_id,agent_id) DO NOTHING",
            (str(uuid.uuid4()), tenant_id, row["id"], agent_id, role, ordinal),
        )


def initialize() -> None:
    """Fail fast unless Flyway has applied a schema version this code needs."""
    with connect() as db:
        try:
            row = db.execute(
                "SELECT max(version::int) AS version FROM flyway_schema_history WHERE success=TRUE"
            ).fetchone()
        except psycopg.Error as error:
            raise RuntimeError(
                "PostgreSQL is not migrated: apply deployments/postgres/migrations with Flyway first"
            ) from error
        if not row or int(row["version"] or 0) < REQUIRED_SCHEMA_VERSION:
            raise RuntimeError(
                f"PostgreSQL schema V{REQUIRED_SCHEMA_VERSION} or newer is required; "
                "run the Flyway migrations before starting IPX services"
            )


def get_db(request: Request) -> Iterator[_PostgresConnection]:
    tenant_id = None
    if request is not None:
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            from services.api.security import decode_token
            tenant_id = decode_token(authorization[7:].strip()).get("tenant")
    db = connect(tenant_id)
    try:
        yield db
    finally:
        db.close()

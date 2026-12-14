"""Shared test helpers and the PostgreSQL test database.

The identity service is the only component that signs access tokens, so tests
mint one directly instead of calling a production issuer: ``issue_token`` mirrors
the claim set Java emits, and ``register_account`` provisions the tenant rows
that Java would normally create. Both live here so a claim-shape change is made
once for the whole suite.

The suite runs against a real PostgreSQL database because that is the only
backend the services support. ``_test_database`` creates and migrates it once
per session; ``_clean_tables`` truncates it before every test, which replaces
the per-test SQLite files the suite used to create.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "deployments/postgres/migrations"

#: The default test database name carries the process id. Two pytest sessions
#: that share ``ipx_test`` race on DROP/CREATE and on ``_apply_migrations``,
#: which shows up as ``tuple concurrently updated`` inside a migration or as a
#: constraint that "does not exist" because the other session had only applied
#: half the history. Each session gets its own database and cannot collide.
_BASE_TEST_DATABASE_URL = os.getenv(
    "IPX_TEST_DATABASE_URL",
    "postgresql://ipx:change-this-local-password@127.0.0.1:55432/ipx_test",
)

if os.getenv("IPX_TEST_DATABASE_URL"):
    # An explicitly named database is an operator decision (a dedicated CI
    # database); do not silently rename it.
    TEST_DATABASE_URL = _BASE_TEST_DATABASE_URL
else:
    TEST_DATABASE_URL = f"{_BASE_TEST_DATABASE_URL}_{os.getpid()}"

#: The services read this at connect time; point them at the test database before
#: any test module imports ``services.api.database``.
os.environ["IPX_DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("IPX_JWT_SECRET", "test-jwt-secret-with-at-least-32-bytes-long")

# ---------------------------------------------------------------------------
# Row builders shared by the delegation / budget suite.
#
# Plain functions, not fixtures: a second definition of the session fixtures
# above in a subdirectory conftest would initialise them twice and drop the
# database the first one is using.
# ---------------------------------------------------------------------------

from decimal import Decimal

from services.agent_runtime.budget_reservation import reserve_budget
from services.agent_runtime.delegation import resolve_agent_version


def seed_agent(db, tenant_id: str, user_id: str, name: str = "Worker") -> str:
    """An Agent with an immutable version already minted.

    Versioning it up front keeps ``resolve_agent_version`` a read-only lookup
    during a concurrency test, so the test measures the engine under test rather
    than version minting.
    """
    agent_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_definitions(id,tenant_id,created_by,name,description) VALUES(?,?,?,?,?)",
        (agent_id, tenant_id, user_id, name, "budget suite agent"),
    )
    db.commit()
    assert resolve_agent_version(db, tenant_id, agent_id)
    return agent_id


def seed_root_run(db, tenant_id: str, user_id: str, agent_id: str) -> str:
    """A root run: its own ``root_run_id``, depth 0, no parent.

    Also creates the ``execution_runs`` index row. ``model_usage`` and
    ``run_events`` reference ``execution_runs``, not ``agent_runs``, so a run
    that wants to record usage has to exist in both.
    """
    conversation_id, run_id = str(uuid.uuid4()), str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) VALUES(?,?,?,?,?)",
        (conversation_id, tenant_id, user_id, None, "budget suite"),
    )
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,conversation_id,question,status,"
        "allowed_tools,max_risk_level,root_run_id,delegation_depth,sandbox_profile) "
        "VALUES(?,?,?,?,?,?,'running',?,'CRITICAL',?,0,'standard')",
        (run_id, tenant_id, user_id, agent_id, conversation_id, "budget suite root", [], run_id),
    )
    from services.api.execution_events import ensure_execution_run

    ensure_execution_run(db, tenant_id, run_id, status="running", created_by=user_id)
    db.commit()
    return run_id


def seed_child_run(
    db,
    *,
    tenant_id: str,
    user_id: str,
    agent_id: str,
    parent_run_id: str,
    root_run_id: str,
    step_id: str,
    sequence: int = 0,
    depth: int = 1,
    status: str = "running",
) -> str:
    """A child run with all lineage fields set, as ``create_child_run`` would."""
    from services.agent_runtime.delegation import create_child_run

    run_id, _created = create_child_run(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        parent_run_id=parent_run_id,
        root_run_id=root_run_id,
        delegation_step_id=step_id,
        child_sequence=sequence,
        target_agent_id=agent_id,
        kb_id=None,
        task=f"child {step_id}",
        depth=depth,
    )
    if status != "queued":
        db.execute(
            "UPDATE agent_runs SET status=? WHERE id=? AND tenant_id=?",
            (status, run_id, tenant_id),
        )
    db.commit()
    return run_id


def seed_legacy_child_without_version(
    db, *, tenant_id: str, user_id: str, agent_id: str,
    parent_run_id: str, root_run_id: str, step_id: str,
    snapshot: dict | None = None,
) -> str:
    """A child run as it looked before Agent version binding existed.

    ``ck_agent_runs_child_has_version`` (V099) now rejects any new child run
    without a version, which is the point. A repair test still needs rows that
    predate it, so this drops the constraint, inserts, and puts it straight
    back — the only honest way to represent "data that predates the rule".
    """
    import json as json_module

    conversation_id, run_id = str(uuid.uuid4()), str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) VALUES(?,?,?,?,?)",
        (conversation_id, tenant_id, user_id, None, "legacy"),
    )
    db.execute(
        "ALTER TABLE agent_runs DROP CONSTRAINT IF EXISTS ck_agent_runs_child_has_version",
    )
    try:
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,conversation_id,question,status,"
            "allowed_tools,max_risk_level,parent_run_id,root_run_id,delegation_step_id,"
            "child_sequence,delegation_depth,definition_snapshot) "
            "VALUES(?,?,?,?,?,?,'completed',?,'MEDIUM',?,?,?,?,?,?)",
            (
                run_id, tenant_id, user_id, agent_id, conversation_id, "legacy child", [],
                parent_run_id, root_run_id, step_id, 0, 1,
                json_module.dumps(snapshot if snapshot is not None else {}),
            ),
        )
        db.commit()
    finally:
        db.execute(
            "ALTER TABLE agent_runs ADD CONSTRAINT ck_agent_runs_child_has_version "
            "CHECK (parent_run_id IS NULL OR agent_version_id IS NOT NULL) NOT VALID",
        )
        db.commit()
    return run_id


def seed_account(
    db,
    *,
    tenant_id: str,
    root_run_id: str,
    owner_run_id: str,
    token_limit: int = 100_000,
    cost_limit_usd: Decimal | str = "2.00",
    parent_account_id: str | None = None,
) -> str:
    """A budget account. ``parent_account_id`` makes it a sub-quota of a parent."""
    account_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO delegation_budget_accounts("
        "id,tenant_id,root_run_id,parent_account_id,owner_run_id,"
        "token_limit,token_used,token_reserved,cost_limit_usd,cost_used_usd,cost_reserved_usd,status) "
        "VALUES(?,?,?,?,?,?,0,0,?,0,0,'active')",
        (
            account_id, tenant_id, root_run_id, parent_account_id, owner_run_id,
            int(token_limit), str(Decimal(str(cost_limit_usd))),
        ),
    )
    db.commit()
    return account_id


def make_reservation(
    db, *, tenant_id: str, account_id: str, key: str, tokens: int = 1000, run_id: str | None = None,
):
    return reserve_budget(
        db,
        tenant_id=tenant_id,
        account_id=account_id,
        tokens=tokens,
        cost_usd=Decimal("0.0100000000"),
        idempotency_key=key,
        run_id=run_id,
    )


def open_conn(tenant_id: str):
    """An independent connection + transaction, for true concurrency tests.

    A single shared connection serialises every call and proves nothing about
    what the database does under contention.
    """
    from services.api import database

    return database.connect(tenant_id)


def runtime_connection():
    """A connection whose ``current_user`` is the non-superuser runtime role.

    ``SET ROLE`` gives the suite the RLS context it needs without knowing - or
    changing - the role's password. The old approach rewrote ``ipx_app``'s
    password on the shared cluster, which broke every running service the next
    time the suite ran against the development database.

    This is deliberately a **bare** psycopg connection: RLS tests assert on
    driver-level behaviour with ``%s`` placeholders and tuple rows. Tests that
    seed rows the way service code does (``?`` placeholders, dict rows, jsonb
    parameters) must use :func:`runtime_app_connection` instead.
    """
    import psycopg

    connection = psycopg.connect(TEST_DATABASE_URL)
    connection.execute("SET ROLE ipx_app")
    connection.commit()
    return connection


def runtime_app_connection():
    """Runtime role on the production adapter layer.

    Service SQL is written for :class:`services.api.database._PostgresConnection`
    (``?`` placeholders, dict rows, jsonb encoding). A bare connection rejects
    it with "0 placeholders but N parameters were passed", so seeding fixtures
    that copy service SQL need this wrapper rather than ``runtime_connection``.
    """
    from services.api import database

    connection = database.connect()
    connection.execute("SET ROLE ipx_app")
    connection.commit()
    return connection


def issue_token(user_id: str, tenant_id: str, roles: list[str] | None = None,
                permissions: list[str] | None = None, ttl: int = 3600) -> str:
    """An HS256 token shaped exactly like the Java identity service's."""
    header = _encode({"alg": "HS256", "typ": "JWT"})
    payload = _encode({
        "sub": str(user_id),
        "tenant_id": str(tenant_id),
        "email": f"{user_id}@example.test",
        "roles": list(roles or []),
        "permissions": list(permissions or []),
        "iat": int(time.time()),
        "exp": int(time.time()) + ttl,
    })
    signing_input = f"{header}.{payload}"
    signature = hmac.new(_secret().encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_encode(signature)}"


def register_account(tenant_name: str = "Test Tenant", name: str = "Test User",
                     email: str | None = None) -> dict:
    """Create a tenant with its first administrator, as the identity service does.

    Returns the same snake_case body ``POST /api/auth/register`` exposes.
    """
    from services.api import database

    email = email or f"user-{uuid.uuid4().hex[:10]}@example.test"
    tenant_id, user_id, role_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    slug = f"t-{uuid.uuid4().hex[:8]}"
    db = database.connect()
    try:
        db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, tenant_name, slug))
        database.set_tenant_context(db, tenant_id)
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (user_id, tenant_id, email, name, "not-a-real-hash"),
        )
        db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'admin')", (role_id, tenant_id))
        db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, user_id, role_id))
        database.seed_agent_platform(db, tenant_id, user_id)
        db.commit()
    finally:
        db.close()
    return {
        "access_token": issue_token(user_id, tenant_id),
        "token_type": "bearer",
        "tenant_slug": slug,
        "user": {"id": user_id, "tenant_id": tenant_id, "email": email, "name": name},
    }


def _secret() -> str:
    from services.api.security import secret_key

    return secret_key()


def _encode(value: dict | bytes) -> str:
    raw = value if isinstance(value, bytes) else json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _psql(url: str, *arguments: str, database: str = "") -> None:
    target = f"{url.rsplit('/', 1)[0]}/{database}" if database else url
    completed = subprocess.run(
        ["psql", "-q", "-v", "ON_ERROR_STOP=1", target, *arguments],
        capture_output=True, text=True,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"psql failed for {target}: {completed.stderr.strip()[:500]}")


def _ensure_database() -> None:
    import psycopg

    database = TEST_DATABASE_URL.rsplit("/", 1)[-1]
    _assert_safe_to_drop(database)
    admin_url = TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres"
    with psycopg.connect(admin_url, autocommit=True) as connection:
        # A fresh database per session keeps migration checksums irrelevant and
        # guarantees the schema matches the checked-in migrations exactly.
        connection.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        connection.execute(f'CREATE DATABASE "{database}"')
        # Migrations grant to the runtime role, which the compose init script
        # normally creates; tests may run against a bare cluster.
        connection.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='ipx_app') "
            "THEN CREATE ROLE ipx_app LOGIN; END IF; END $$"
        )
        # The role's password is never touched here: the cluster may be the same
        # one the development stack runs against, and rewriting the credential
        # would lock every running service out. Isolation tests use
        # `runtime_connection()`, which switches role instead.


def _assert_safe_to_drop(database: str) -> None:
    """Refuse to drop a database whose name does not say it is a test database.

    ``_ensure_database`` drops the target database before recreating it, even
    when ``IPX_TEST_DATABASE_URL`` names it explicitly. A typo that points the
    suite at a development or production database would therefore destroy it
    on the next run. Names that contain ``test`` (the default ``ipx_test_<pid>``
    and CI's ``ipx_test``) pass; anything else needs ``IPX_TEST_ALLOW_DROP=1``.
    """
    if "test" in database.lower() or os.getenv("IPX_TEST_ALLOW_DROP") == "1":
        return
    raise RuntimeError(
        f"refusing to DROP DATABASE {database!r}: the name does not contain 'test'. "
        "Point IPX_TEST_DATABASE_URL at a dedicated test database, or set "
        "IPX_TEST_ALLOW_DROP=1 if dropping this database is really intended."
    )


FLYWAY_HISTORY = (
    "CREATE TABLE flyway_schema_history (installed_rank int PRIMARY KEY, version varchar(50), "
    "description varchar(200), type varchar(20), script varchar(1000), checksum int, "
    "installed_by varchar(100), installed_on timestamptz DEFAULT now(), execution_time int, "
    "success boolean)"
)


#: Migration filenames are ``V<digits>__<description>.sql``. The version is the
#: digits, parsed numerically — never by slicing the name. ``int(name[1:4])``
#: silently stops working at V1000, and a lexicographic ``sorted()`` puts
#: ``V100__`` before ``V099__`` because ``"10" < "9"``. Flyway orders by version
#: number, so a loader that does not is applying a different history than the
#: one production sees.
MIGRATION_NAME = re.compile(r"^V(\d+)__")


def migration_version(path) -> int:
    match = MIGRATION_NAME.match(path.name)
    if not match:
        raise ValueError(f"Invalid migration filename: {path.name}")
    return int(match.group(1))


def migration_files() -> list:
    """Every migration, ordered by version number the way Flyway does."""
    return sorted(MIGRATIONS.glob("V*.sql"), key=migration_version)


def _apply_migrations() -> None:
    """Apply every migration in order, recording them the way Flyway would."""
    # Flyway owns this table; V020 grants SELECT on it, so it must exist first.
    _psql(TEST_DATABASE_URL, "-c", FLYWAY_HISTORY)
    for rank, path in enumerate(migration_files(), start=1):
        _psql(TEST_DATABASE_URL, "-f", str(path))
        version = migration_version(path)
        # ``installed_rank`` is a running counter, not the script version: two
        # scripts sharing a version prefix (V042) would otherwise collide.
        _psql(
            TEST_DATABASE_URL, "-c",
            "INSERT INTO flyway_schema_history(installed_rank,version,description,type,script,success) "
            f"VALUES({rank},'{version}','test','SQL','{path.name}',true)",
        )


#: Guard against a second initialisation of the session database in one process.
#: A subprocess gets its own database name (see TEST_DATABASE_URL), but a
#: re-imported/aliased fixture must not DROP the database another fixture uses.
_TEST_DATABASE_STATE = {"initialised": False}


def pytest_collection_modifyitems(session, items, config):
    """Reject duplicate session DB fixtures instead of silently double-migrating.

    A subdirectory conftest that redefines ``_test_database`` makes the items in
    that directory use the second definition while every other item still uses
    this one. Both session fixtures initialise, and the second ``DROP DATABASE``
    takes away the database the first one is using.

    Only items in subdirectories can see a second definition, so root-level
    items are skipped. ``FixtureManager.getfixturedefs`` is used instead of the
    private ``_arg2fixturedefs`` mapping, which no longer exists in pytest 9.
    """
    tests_root = Path(__file__).parent
    for item in items:
        if Path(str(item.fspath)).parent == tests_root:
            continue
        definitions = session._fixturemanager.getfixturedefs("_test_database", item) or ()
        if len(definitions) > 1:
            raise pytest.UsageError(
                f"_test_database is defined more than once for {item.nodeid}; "
                "a subdirectory conftest must not override the session database fixture"
            )


@pytest.fixture(scope="session", autouse=True)
def _test_database():
    """Create, migrate and version the PostgreSQL database used by the suite."""
    if os.getenv("IPX_UNIT_ONLY") == "1":
        # ``make unit`` 只跑纯内存的共享内核测试。用环境变量而不是在这里
        # 按路径判断，是因为在子目录 conftest 里重定义同名 session fixture
        # 会让这个 fixture 被初始化两次——第二次 DROP 掉正在使用的数据库。
        yield None
        return
    if _TEST_DATABASE_STATE["initialised"]:
        yield None
        return
    _TEST_DATABASE_STATE["initialised"] = True
    try:
        import psycopg  # noqa: F401
    except ImportError as error:  # pragma: no cover - environment problem
        pytest.skip(f"PostgreSQL driver missing: {error}")
    _ensure_database()
    _apply_migrations()
    try:
        yield None
    finally:
        _drop_database()


def _drop_database() -> None:
    """Drop the session database so repeated runs do not accumulate them.

    Only the per-process database is dropped. An explicitly named
    ``IPX_TEST_DATABASE_URL`` belongs to whoever set it and is left alone.
    """
    if os.getenv("IPX_TEST_DATABASE_URL"):
        return
    import psycopg

    database = TEST_DATABASE_URL.rsplit("/", 1)[-1]
    admin_url = TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres"
    try:
        with psycopg.connect(admin_url, autocommit=True) as connection:
            connection.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    except Exception:  # teardown must never mask a test failure
        pass


@pytest.fixture(autouse=True)
def _clean_tables(_test_database):
    """Truncate every table so each test starts from an empty schema."""
    if os.getenv("IPX_UNIT_ONLY") == "1":
        yield None
        return
    import psycopg

    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as connection:
        tables = [
            row[0] for row in connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename<>'flyway_schema_history'"
            ).fetchall()
        ]
        if tables:
            quoted = ", ".join(f'"{table}"' for table in tables)
            connection.execute(f"TRUNCATE {quoted} RESTART IDENTITY CASCADE")
    yield


@pytest.fixture
def db_rows():
    """A connection without a tenant setting, for arranging test data."""
    from services.api import database

    db = database.connect()
    try:
        yield db
    finally:
        db.close()

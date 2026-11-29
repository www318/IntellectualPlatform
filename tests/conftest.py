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
import subprocess
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "deployments/postgres/migrations"

#: Override in CI: ``IPX_TEST_DATABASE_URL=postgresql://user:pass@host:5432/ipx_test``.
TEST_DATABASE_URL = os.getenv(
    "IPX_TEST_DATABASE_URL",
    "postgresql://ipx:change-this-local-password@127.0.0.1:55432/ipx_test",
)

#: The services read this at connect time; point them at the test database before
#: any test module imports ``services.api.database``.
os.environ["IPX_DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("IPX_JWT_SECRET", "test-jwt-secret-with-at-least-32-bytes-long")

def runtime_connection():
    """A connection whose ``current_user`` is the non-superuser runtime role.

    ``SET ROLE`` gives the suite the RLS context it needs without knowing - or
    changing - the role's password. The old approach rewrote ``ipx_app``'s
    password on the shared cluster, which broke every running service the next
    time the suite ran against the development database.
    """
    import psycopg

    connection = psycopg.connect(TEST_DATABASE_URL)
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


FLYWAY_HISTORY = (
    "CREATE TABLE flyway_schema_history (installed_rank int PRIMARY KEY, version varchar(50), "
    "description varchar(200), type varchar(20), script varchar(1000), checksum int, "
    "installed_by varchar(100), installed_on timestamptz DEFAULT now(), execution_time int, "
    "success boolean)"
)


def _apply_migrations() -> None:
    """Apply every migration in order, recording them the way Flyway would."""
    # Flyway owns this table; V020 grants SELECT on it, so it must exist first.
    _psql(TEST_DATABASE_URL, "-c", FLYWAY_HISTORY)
    for rank, path in enumerate(sorted(MIGRATIONS.glob("V*.sql")), start=1):
        _psql(TEST_DATABASE_URL, "-f", str(path))
        version = int(path.name[1:4])
        # ``installed_rank`` is a running counter, not the script version: two
        # scripts sharing a version prefix (V042) would otherwise collide.
        _psql(
            TEST_DATABASE_URL, "-c",
            "INSERT INTO flyway_schema_history(installed_rank,version,description,type,script,success) "
            f"VALUES({rank},'{version}','test','SQL','{path.name}',true)",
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
    try:
        import psycopg  # noqa: F401
    except ImportError as error:  # pragma: no cover - environment problem
        pytest.skip(f"PostgreSQL driver missing: {error}")
    _ensure_database()
    _apply_migrations()
    yield None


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

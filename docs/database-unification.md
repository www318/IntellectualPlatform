# Database unification status

## Current status: PostgreSQL only (2026-11-29)

PostgreSQL **is** the business database for Java Identity, the Python API, the MCP service,
the Feishu workers and the Temporal activities, and it is the only backend the code knows.
Flyway owns the schema; `services/api/database.py::initialize()` refuses to start unless
`flyway_schema_history` reports V072 or newer (the required version is the
`REQUIRED_SCHEMA_VERSION` constant, currently 72; `tests/test_schema_version.py`
asserts it equals the newest migration under `deployments/postgres/migrations`).
`IPX_DATABASE_URL` is required — there is no SQLite fallback, and no runtime DDL.

Evidence:

| Check | Result |
|---|---|
| `GET /api/health/ready` | `{"status":"ready"}` (no `backend` field: one backend) |
| Compose DSNs (`api`, `mcp-server`, `feishu-worker`, `ingestion-worker`, `outbox-relay`, `reconcile`, `approval-worker`, `agent-worker`) | `IPX_DATABASE_URL` set for every service |
| Flyway history | V001–V050 applied, `success = true` |
| Python runtime tables | `V017__python_runtime_schema_compat.sql` (`agent_conversations`, `agent_messages`, `agent_run_steps`, `feishu_user_mappings`, `feishu_chat_bindings`, `feishu_processed_events`, `feishu_approval_cards`), `feishu_conversations` by V024, `feishu_outbox_events` by V005 |
| Tests | `pytest` runs against a real database: `IPX_TEST_DATABASE_URL` (default `postgresql://...@127.0.0.1:55432/ipx_test`), created and migrated by `tests/conftest.py`, truncated before every test |
| CI | `.github/workflows/ci.yml` starts a `postgres:17` service and installs `postgresql-client` |

What changed in this pass:

1. Deleted the SQLite branch (`sqlite3`, `PRAGMA`, `initialize()` DDL, `DB_PATH`) and the
   `INSERT OR IGNORE` → `ON CONFLICT` regex; call sites now use PostgreSQL syntax directly.
2. Replaced the regex-based JSONB parameter detection with type-driven adaptation
   (`dict`/`list` → `Jsonb`), and load `uuid` columns as text so identifiers stay strings.
3. Only `?` → `%s` translation remains, in one function (`_to_pyformat`); it is a paramstyle
   shim, not a dialect emulation, and has its own tests in `tests/test_sql_adapter.py`.
4. Removed every `is_postgres()` branch: Feishu scope/card queries call their SECURITY
   DEFINER functions, and the workers/reconciler no longer take a `postgres=` flag.
5. `scripts/migrate_sqlite_to_postgres.py` is gone: there is no SQLite source left to import.

Known trade-off: the test suite connects as the database owner (needed to arrange fixtures and
truncate), so RLS is asserted explicitly through `ipx_app` in
`tests/test_sql_adapter.py::test_tenant_context_hides_another_tenants_rows` rather than by every
test. Production connections still run as `ipx_app` with `app.tenant_id` set per request.

---

## Historical record (before the switch)

The following notes describe the adapter groundwork and the gated plan that was in place
*before* the switch to PostgreSQL. They are kept for traceability; read them as history.

### Target

PostgreSQL is the single business database for Java Identity, the Python API, MCP service, Feishu workers, and Temporal Activities. Flyway owns schema changes. SQLite remains available only for isolated unit tests; production/local Compose services must not each persist an independent SQLite database.

### Work started (historical)

- Added `psycopg` to Python runtime dependencies.
- Added a small connection compatibility layer in `services/api/database.py` to support PostgreSQL connections, qmark placeholders, `INSERT OR IGNORE`, and row access by both field name and numeric index. Existing SQLite behavior remains available for current unit tests.
- Added tests for SQL translation and the hybrid row adapter.

This is adapter groundwork only. PostgreSQL is **not yet the active Python business database**.

### Blocking schema and security work (all completed)

The current Python SQLite schema has 30 tables. Flyway creates many equivalent PostgreSQL tables, but their column contracts differ. Seven Python tables are absent from Flyway: `agent_conversations`, `agent_messages`, `agent_run_steps`, `feishu_approval_cards`, `feishu_chat_bindings`, `feishu_processed_events`, and `feishu_user_mappings`. Other differences include JSON text versus JSONB, `audit_logs.user_id` versus `actor_user_id`, document version/content fields, workflow JSON field names, and the mandatory `tenant_id` on `user_roles`.

Before enabling PostgreSQL for Python services, the migration must also:

1. Add an additive Flyway migration for missing tables/columns and data compatibility.
2. Make Python registration and login use the canonical tenant/user schema and a mutually compatible password/JWT format with Identity.
3. Set `app.tenant_id` on each HTTP request and on every MCP, Feishu, approval, and Temporal Activity connection before tenant-protected queries. Use transaction-safe RLS context and verify it cannot leak across requests.
4. Replace SQLite-only `executescript`, `PRAGMA`, `SELECT changes()`, and error handling with dialect-safe repository operations.
5. Switch Compose API and every Python worker to the PostgreSQL DSN and make each depend on successful Flyway migration.
6. Migrate existing local SQLite tenants and data with a resumable, checksummed import, then verify row counts and foreign keys before retiring the volume.
7. Run cross-tenant tests against a non-owner PostgreSQL role, all Python tests, Java tests, and the end-to-end workflow/approval/Feishu flows.

The Compose switch is deliberately gated on those steps: changing the DSN alone would start a second incompatible schema path or fail under PostgreSQL RLS.

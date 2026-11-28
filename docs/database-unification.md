# Database unification status

## Current status: done (2026-11-28)

PostgreSQL **is** the business database for Java Identity, the Python API, the MCP service,
the Feishu workers and the Temporal activities. Flyway owns the schema; the Python services
refuse to start unless the PostgreSQL schema is at V023 or newer (current local version: V024).

Evidence:

| Check | Result |
|---|---|
| `GET /api/health/ready` | `{"status":"ready","backend":"postgresql"}` |
| Compose DSNs (`api`, `mcp-server`, `feishu-worker`, `ingestion-worker`, `outbox-relay`, `reconcile`, `approval-worker`, `agent-worker`) | `IPX_DATABASE_URL` set; the SQLite branch is disabled as soon as it is set |
| Flyway history | V001–V024 applied, `success = true` |
| Python runtime tables once missing from Flyway | created by `V017__python_runtime_schema_compat.sql` (`agent_conversations`, `agent_messages`, `agent_run_steps`, `feishu_user_mappings`, `feishu_chat_bindings`, `feishu_processed_events`, `feishu_approval_cards`), `feishu_conversations` by V024, `feishu_outbox_events` by V005 |
| Existing local tenant data | imported from SQLite with `scripts/migrate_sqlite_to_postgres.py`; the old file is kept as a backup |

SQLite is now only a unit-test backend: it is selected when `IPX_DATABASE_URL` is **unset**,
it is initialised by `services/api/database.py::initialize()`, and it must never be used by a
Compose service.

Remaining database-level work — not blocking the current deployment, but required before
declaring the platform production-ready:

1. Python registration/login still issues its own HS256 token; Java Identity is the intended
   single issuer (shared key material / JWKS not implemented).
2. The Python side keeps `qmark` placeholders translated to `%s`; a native repository layer
   would make dialect limitations explicit instead of emulated.
3. Cross-tenant tests run against the `ipx_app` role; RLS bypass by a superuser connection is
   still possible if an operator changes the DSN.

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

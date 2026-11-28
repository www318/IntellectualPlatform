# Database unification status

## Target

PostgreSQL is the single business database for Java Identity, the Python API, MCP service, Feishu workers, and Temporal Activities. Flyway owns schema changes. SQLite remains available only for isolated unit tests; production/local Compose services must not each persist an independent SQLite database.

## Work started

- Added `psycopg` to Python runtime dependencies.
- Added a small connection compatibility layer in `services/api/database.py` to support PostgreSQL connections, qmark placeholders, `INSERT OR IGNORE`, and row access by both field name and numeric index. Existing SQLite behavior remains available for current unit tests.
- Added tests for SQL translation and the hybrid row adapter.

This is adapter groundwork only. PostgreSQL is **not yet the active Python business database**.

## Blocking schema and security work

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

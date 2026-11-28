from __future__ import annotations

import os
import json
import hashlib
import sqlite3
import uuid
import re
from pathlib import Path
from typing import Iterator
from fastapi import Request
from services.agent_runtime.approval_gate import snapshot_digest

DEFAULT_SQLITE_URL = "sqlite:///./data/ipx.db"

#: Configured backend. Empty means "use the zero-dependency local SQLite file".
#: Any non-empty value must be a PostgreSQL URL: once an operator names a
#: database, the SQLite branch is disabled instead of silently taking over.
DATABASE_URL = os.getenv("IPX_DATABASE_URL", "").strip()


def _postgres_enabled() -> bool:
    return DATABASE_URL.startswith(("postgresql://", "postgres://"))


def is_postgres() -> bool:
    return _postgres_enabled()


def sqlite_enabled() -> bool:
    """SQLite is only available when no IPX_DATABASE_URL is configured."""
    return not DATABASE_URL


def database_url() -> str:
    """The URL actually connected to; never empty."""
    return DATABASE_URL or DEFAULT_SQLITE_URL


def backend_name() -> str:
    return "postgresql" if _postgres_enabled() else "sqlite"


class _HybridRow(dict):
    """Mapping row that preserves SQLite's legacy integer column lookup."""

    def __getitem__(self, key):
        if isinstance(key, int):
            key = tuple(self.keys())[key]
        return super().__getitem__(key)


def _postgres_row(cursor):
    from psycopg.rows import dict_row
    mapping_factory = dict_row(cursor)
    return lambda values: _HybridRow(mapping_factory(values)) if values is not None else None


def _translate_sql(sql: str) -> str:
    """Translate the small SQLite syntax subset used by the API to PostgreSQL."""
    ignore = bool(re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+", sql, flags=re.I))
    sql = re.sub(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+", "INSERT INTO ", sql, flags=re.I)
    # Replace qmark parameters outside quoted string literals.
    output, quote, i = [], None, 0
    while i < len(sql):
        char = sql[i]
        if quote:
            output.append(char)
            if char == quote:
                if i + 1 < len(sql) and sql[i + 1] == quote:
                    output.append(sql[i + 1]); i += 1
                else:
                    quote = None
        elif char in ("'", '"'):
            quote = char; output.append(char)
        elif char == "?":
            output.append("%s")
        else:
            output.append(char)
        i += 1
    translated = "".join(output).strip()
    if ignore:
        translated = translated.rstrip(";") + " ON CONFLICT DO NOTHING"
    return translated


_JSONB_COLUMNS = {
    "audit_logs": {"details"},
    "tool_definitions": {"input_schema_json"},
    "tool_executions": {"arguments_json", "result_json"},
    "agent_messages": {"citations_json"},
    "agent_run_steps": {"arguments_json", "result_json"},
    "mcp_servers": {"endpoint_discovered_tools"},
    "outbox_events": {"payload"},
    "feishu_outbox_events": {"payload"},
}


def _split_sql_list(source: str) -> list[str]:
    parts, start, depth, quote, index = [], 0, 0, None, 0
    while index < len(source):
        char = source[index]
        if quote:
            if char == quote:
                if index + 1 < len(source) and source[index + 1] == quote:
                    index += 1
                else:
                    quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(source[start:index].strip()); start = index + 1
        index += 1
    parts.append(source[start:].strip())
    return parts


def _qmark_count(source: str) -> int:
    count, quote, index = 0, None, 0
    while index < len(source):
        char = source[index]
        if quote:
            if char == quote:
                if index + 1 < len(source) and source[index + 1] == quote:
                    index += 1
                else:
                    quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == "?":
            count += 1
        index += 1
    return count


def _jsonb_parameter_indexes(sql: str) -> set[int]:
    insert = re.search(r"INSERT\s+(?:OR\s+IGNORE\s+)?INTO\s+(\w+)\s*\((.*?)\)\s*VALUES\s*\((.*?)\)", sql, re.I | re.S)
    if insert:
        table, columns, values = insert.groups()
        columns, values = _split_sql_list(columns), _split_sql_list(values)
        offset, indexes = 0, set()
        for column, value in zip(columns, values):
            count = _qmark_count(value)
            if column.strip().strip('"').lower() in _JSONB_COLUMNS.get(table.lower(), set()):
                indexes.update(range(offset, offset + count))
            offset += count
        return indexes
    update = re.search(r"UPDATE\s+(\w+)\s+SET\s+(.*?)(?:\s+WHERE\s+|$)", sql, re.I | re.S)
    if update:
        table, assignments = update.groups()
        offset, indexes = 0, set()
        for assignment in _split_sql_list(assignments):
            column, _, expression = assignment.partition("=")
            count = _qmark_count(expression)
            if column.strip().strip('"').lower() in _JSONB_COLUMNS.get(table.lower(), set()):
                indexes.update(range(offset, offset + count))
            offset += count
        return indexes
    return set()


class _PostgresConnection:
    """Thin DB-API compatibility layer for existing qmark-based service SQL."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, parameters=()):
        values = list(parameters)
        if values:
            from psycopg.types.json import Jsonb
            for index in _jsonb_parameter_indexes(sql):
                if index < len(values) and values[index] is not None and not isinstance(values[index], Jsonb):
                    value = values[index]
                    values[index] = Jsonb(json.loads(value) if isinstance(value, str) else value)
        return self._connection.execute(_translate_sql(sql), tuple(values))

    def set_tenant_context(self, tenant_id: str) -> None:
        self._connection.execute("SELECT set_config('app.tenant_id', %s::text, false)", (str(tenant_id),))
        self._connection.commit()

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, exc_type, exc, traceback):
        return self._connection.__exit__(exc_type, exc, traceback)

    def __getattr__(self, name):
        return getattr(self._connection, name)


def set_tenant_context(connection, tenant_id: str) -> None:
    if _postgres_enabled():
        connection.set_tenant_context(tenant_id)


def is_integrity_error(error: Exception) -> bool:
    if isinstance(error, sqlite3.IntegrityError):
        return True
    if _postgres_enabled():
        import psycopg
        return isinstance(error, psycopg.IntegrityError)
    return False


def _database_path() -> str:
    if _postgres_enabled():
        return ""
    if DATABASE_URL:
        raise RuntimeError(
            "IPX_DATABASE_URL must be a postgresql:// URL; unset it to use the local SQLite default"
        )
    path = DEFAULT_SQLITE_URL.removeprefix("sqlite:///")
    if path == ":memory:":
        return path
    db_path = Path(path)
    if not db_path.is_absolute():
        db_path = Path.cwd() / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return str(db_path)


DB_PATH = _database_path()


def connect(tenant_id: str | None = None):
    if _postgres_enabled():
        import psycopg
        from psycopg.types.json import set_json_loads
        connection = psycopg.connect(database_url(), row_factory=_postgres_row)
        set_json_loads(lambda raw: raw.decode("utf-8") if isinstance(raw, bytes) else raw, connection)
        # Every service connection is short-lived. A session-scoped setting keeps
        # tenant RLS active across the route's explicit transaction commits.
        wrapped = _PostgresConnection(connection)
        if tenant_id:
            wrapped.set_tenant_context(tenant_id)
        return wrapped
    if not sqlite_enabled():
        raise RuntimeError("IPX_DATABASE_URL is set, so the SQLite branch is disabled")
    connection = sqlite3.connect(DB_PATH, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def seed_agent_platform(db: sqlite3.Connection, tenant_id: str, user_id: str) -> str:
    agent = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'", (tenant_id,)).fetchone()
    if agent is None:
        agent_id = str(uuid.uuid4())
        db.execute("INSERT INTO agent_definitions(id,tenant_id,created_by,name,description) VALUES(?,?,?,'Knowledge Assistant','Default tenant knowledge assistant')", (agent_id, tenant_id, user_id))
    else:
        agent_id = agent["id"]
    tool = db.execute("SELECT id FROM tool_definitions WHERE tenant_id=? AND name='knowledge_search' AND version='1.0.0'", (tenant_id,)).fetchone()
    if tool is None:
        tool_id = str(uuid.uuid4())
        schema = {"type": "object", "properties": {"knowledge_base_id": {"type": "string"}, "query": {"type": "string", "minLength": 2}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, "required": ["knowledge_base_id", "query"], "additionalProperties": False}
        db.execute("INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level) VALUES(?,?,'knowledge_search','1.0.0','Search documents accessible in the authenticated tenant knowledge base',?,'builtin','LOW')", (tool_id, tenant_id, json.dumps(schema)))
    else:
        tool_id = tool["id"]
    db.execute("INSERT OR IGNORE INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled) VALUES(?,?,?,?,TRUE)", (str(uuid.uuid4()), tenant_id, agent_id, tool_id))
    return agent_id


def initialize() -> None:
    if _postgres_enabled():
        with connect() as db:
            try:
                row = db.execute(
                    "SELECT version FROM flyway_schema_history WHERE success=TRUE ORDER BY installed_rank DESC LIMIT 1"
                ).fetchone()
            except Exception as error:
                raise RuntimeError("PostgreSQL must be migrated by Flyway before starting IPX API/Workers") from error
            if not row or int(row["version"]) < 23:
                raise RuntimeError("PostgreSQL schema V023 or newer is required before starting IPX API/Workers")
        return
    with connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS tenants (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
                email TEXT NOT NULL, display_name TEXT NOT NULL, password_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tenant_id, email)
            );
            CREATE TABLE IF NOT EXISTS knowledge_bases (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
                name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
                created_by TEXT REFERENCES users(id),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
                knowledge_base_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
                filename TEXT NOT NULL, media_type TEXT NOT NULL, content TEXT NOT NULL,
                byte_size INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'indexed', checksum TEXT NOT NULL DEFAULT '',
                object_key TEXT NOT NULL DEFAULT '', created_by TEXT REFERENCES users(id),
                chunk_count INTEGER NOT NULL DEFAULT 0, index_error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS document_chunks (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                knowledge_base_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
                document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                version INTEGER NOT NULL, chunk_index INTEGER NOT NULL, text TEXT NOT NULL,
                start_offset INTEGER NOT NULL DEFAULT 0, end_offset INTEGER NOT NULL DEFAULT 0,
                page_start INTEGER, page_end INTEGER,
                token_count INTEGER NOT NULL DEFAULT 0, embedding_model TEXT NOT NULL DEFAULT '',
                embedding_dim INTEGER NOT NULL DEFAULT 0, content_hash TEXT NOT NULL DEFAULT '',
                indexed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(document_id, version, chunk_index)
            );
            CREATE TABLE IF NOT EXISTS ingestion_jobs (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                version INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
                attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '',
                idempotency_key TEXT NOT NULL, lease_until INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tenant_id, idempotency_key)
            );
            CREATE TABLE IF NOT EXISTS model_usage (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                purpose TEXT NOT NULL, model TEXT NOT NULL DEFAULT '',
                prompt_tokens INTEGER NOT NULL DEFAULT 0, completion_tokens INTEGER NOT NULL DEFAULT 0,
                latency_ms INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'ok',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS organizations (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                name TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tenant_id, name)
            );
            CREATE TABLE IF NOT EXISTS departments (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                organization_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                name TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(organization_id, name)
            );
            CREATE TABLE IF NOT EXISTS roles (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                name TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tenant_id, name)
            );
            CREATE TABLE IF NOT EXISTS user_roles (
                tenant_id TEXT,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                role_id TEXT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
                PRIMARY KEY(user_id, role_id)
            );
            CREATE TABLE IF NOT EXISTS audit_logs (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
                action TEXT NOT NULL, resource_type TEXT NOT NULL, resource_id TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS mcp_servers (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                name TEXT NOT NULL, endpoint_url TEXT NOT NULL, auth_env TEXT NOT NULL DEFAULT '',
                protocol_version TEXT NOT NULL DEFAULT '2025-11-25', status TEXT NOT NULL DEFAULT 'active',
                endpoint_health_status TEXT NOT NULL DEFAULT 'UNKNOWN',
                endpoint_last_checked_at REAL NOT NULL DEFAULT 0,
                endpoint_last_error TEXT NOT NULL DEFAULT '',
                endpoint_consecutive_failures INTEGER NOT NULL DEFAULT 0,
                endpoint_circuit_open_until REAL NOT NULL DEFAULT 0,
                endpoint_discovered_tools TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(tenant_id,name)
            );
            CREATE TABLE IF NOT EXISTS tool_definitions (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                name TEXT NOT NULL, version TEXT NOT NULL, description TEXT NOT NULL,
                input_schema_json TEXT NOT NULL, transport TEXT NOT NULL CHECK(transport IN ('builtin','mcp')),
                server_id TEXT REFERENCES mcp_servers(id) ON DELETE CASCADE,
                remote_name TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
                risk_level TEXT NOT NULL DEFAULT 'HIGH' CHECK(risk_level IN ('LOW','MEDIUM','HIGH','CRITICAL')),
                -- Written by the Java tool registry (V013/V017 on PostgreSQL) so
                -- both backends can hold the same row.
                execution_mode TEXT NOT NULL DEFAULT 'REMOTE',
                timeout_ms INTEGER NOT NULL DEFAULT 30000,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tenant_id,name,version)
            );
            CREATE TABLE IF NOT EXISTS agent_definitions (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                created_by TEXT REFERENCES users(id) ON DELETE SET NULL, name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active',
                max_steps INTEGER NOT NULL DEFAULT 8, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tenant_id,name)
            );
            CREATE TABLE IF NOT EXISTS agent_tool_bindings (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                agent_id TEXT NOT NULL REFERENCES agent_definitions(id) ON DELETE CASCADE,
                tool_id TEXT NOT NULL REFERENCES tool_definitions(id) ON DELETE CASCADE,
                enabled INTEGER NOT NULL DEFAULT 1, requires_approval INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(agent_id,tool_id)
            );
            CREATE TABLE IF NOT EXISTS tool_executions (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                agent_id TEXT REFERENCES agent_definitions(id) ON DELETE SET NULL,
                run_id TEXT REFERENCES agent_runs(id) ON DELETE SET NULL,
                tool_id TEXT REFERENCES tool_definitions(id) ON DELETE SET NULL,
                requested_by TEXT REFERENCES users(id) ON DELETE SET NULL,
                tool_name TEXT NOT NULL, status TEXT NOT NULL,
                tool_version TEXT NOT NULL DEFAULT '',
                endpoint_url TEXT NOT NULL DEFAULT '',
                arguments_json TEXT NOT NULL, result_json TEXT NOT NULL DEFAULT '{}',
                error TEXT NOT NULL DEFAULT '', duration_ms INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS tool_approvals (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                execution_id TEXT NOT NULL UNIQUE REFERENCES tool_executions(id) ON DELETE CASCADE,
                requested_by TEXT NOT NULL REFERENCES users(id), resolved_by TEXT REFERENCES users(id),
                approver_user_id TEXT REFERENCES users(id),
                status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','expired')),
                reason TEXT NOT NULL DEFAULT '', expires_at TEXT NOT NULL,
                arguments_sha256 TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, resolved_at TEXT
            );
            CREATE TABLE IF NOT EXISTS feishu_user_mappings (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                open_id TEXT NOT NULL, default_knowledge_base_id TEXT REFERENCES knowledge_bases(id) ON DELETE SET NULL,
                enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tenant_id,open_id)
            );
            CREATE TABLE IF NOT EXISTS feishu_chat_bindings (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                chat_id TEXT NOT NULL, knowledge_base_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
                enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tenant_id,chat_id)
            );
            CREATE TABLE IF NOT EXISTS feishu_processed_events (
                event_id TEXT PRIMARY KEY, status TEXT NOT NULL,
                lease_until INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS mcp_request_nonces (
                nonce TEXT PRIMARY KEY, expires_at INTEGER NOT NULL
            );
            -- Transactional outbox. Writers only INSERT inside their business
            -- transaction; services/outbox_relay delivers and stamps published_at.
            CREATE TABLE IF NOT EXISTS outbox_events (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
                aggregate_type TEXT NOT NULL, aggregate_id TEXT NOT NULL, event_type TEXT NOT NULL,
                payload TEXT NOT NULL, occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                published_at TEXT, publish_attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '', next_attempt_at TEXT, dead_lettered_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_outbox_pending
                ON outbox_events(next_attempt_at) WHERE published_at IS NULL AND dead_lettered_at IS NULL;
            CREATE TABLE IF NOT EXISTS feishu_conversations (
                tenant_id TEXT NOT NULL REFERENCES tenants(id), chat_id TEXT NOT NULL,
                open_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (tenant_id, chat_id, open_id)
            );
            CREATE TABLE IF NOT EXISTS feishu_outbox_events (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
                inbox_event_id TEXT NOT NULL UNIQUE, topic TEXT NOT NULL DEFAULT 'ipx.agent.run',
                payload TEXT NOT NULL, published_at TEXT,
                publish_attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '',
                next_attempt_at TEXT, dead_lettered_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_feishu_outbox_pending
                ON feishu_outbox_events(next_attempt_at) WHERE published_at IS NULL AND dead_lettered_at IS NULL;
            CREATE TABLE IF NOT EXISTS feishu_approval_cards (
                approval_id TEXT PRIMARY KEY REFERENCES tool_approvals(id) ON DELETE CASCADE,
                tenant_id TEXT NOT NULL REFERENCES tenants(id), approver_open_id TEXT NOT NULL,
                message_id TEXT NOT NULL, delivered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS feishu_approval_origins (
                approval_id TEXT PRIMARY KEY REFERENCES tool_approvals(id) ON DELETE CASCADE,
                tenant_id TEXT NOT NULL REFERENCES tenants(id),
                chat_id TEXT NOT NULL DEFAULT '', message_id TEXT NOT NULL,
                requester_open_id TEXT NOT NULL DEFAULT '', notified_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS feishu_message_deliveries (
                event_id TEXT PRIMARY KEY, tenant_id TEXT, message_id TEXT NOT NULL,
                request_uuid TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL CHECK(status IN ('STARTED','SENT','UNCERTAIN')),
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS agent_conversations (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                knowledge_base_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
                title TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS agent_runs (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                agent_id TEXT REFERENCES agent_definitions(id) ON DELETE SET NULL,
                knowledge_base_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
                conversation_id TEXT NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE,
                question TEXT NOT NULL, status TEXT NOT NULL,
                answer TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS agent_run_steps (
                id TEXT PRIMARY KEY, tenant_id TEXT, run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
                step_index INTEGER NOT NULL, tool_name TEXT NOT NULL, status TEXT NOT NULL,
                arguments_json TEXT NOT NULL, result_json TEXT NOT NULL DEFAULT '{}',
                error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                completed_at TEXT, UNIQUE(run_id, step_index)
            );
            CREATE TABLE IF NOT EXISTS agent_run_checkpoints (
                tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
                checkpoint_key TEXT NOT NULL, checkpoint_type TEXT NOT NULL,
                state_json TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(tenant_id,run_id,checkpoint_key)
            );
            CREATE TABLE IF NOT EXISTS workflow_definitions (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', active_version INTEGER NOT NULL DEFAULT 0,
                created_by TEXT REFERENCES users(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(tenant_id,name)
            );
            CREATE TABLE IF NOT EXISTS workflow_definition_versions (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                workflow_id TEXT NOT NULL REFERENCES workflow_definitions(id) ON DELETE CASCADE,
                version INTEGER NOT NULL, definition_json TEXT NOT NULL, definition_sha256 TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'published', created_by TEXT REFERENCES users(id),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(tenant_id,workflow_id,version)
            );
            CREATE TABLE IF NOT EXISTS workflow_runs (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                workflow_id TEXT NOT NULL REFERENCES workflow_definitions(id), version_id TEXT NOT NULL REFERENCES workflow_definition_versions(id),
                version INTEGER NOT NULL, started_by TEXT REFERENCES users(id), temporal_workflow_id TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL, input_json TEXT NOT NULL DEFAULT '{}', result_json TEXT NOT NULL DEFAULT '{}',
                error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                started_at TEXT, completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS workflow_node_runs (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                workflow_run_id TEXT NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
                node_id TEXT NOT NULL, node_type TEXT NOT NULL, status TEXT NOT NULL,
                input_json TEXT NOT NULL DEFAULT '{}', output_json TEXT NOT NULL DEFAULT '{}',
                error TEXT NOT NULL DEFAULT '', attempt_count INTEGER NOT NULL DEFAULT 0,
                compensation_json TEXT NOT NULL DEFAULT '{}',
                started_at TEXT, completed_at TEXT, UNIQUE(workflow_run_id,node_id)
            );
            CREATE TABLE IF NOT EXISTS agent_tool_executions (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
                run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
                idempotency_key TEXT NOT NULL, tool_call_id TEXT NOT NULL,
                tool_name TEXT NOT NULL, arguments_sha256 TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('STARTED','SUCCEEDED','UNCERTAIN')),
                attempt_count INTEGER NOT NULL DEFAULT 1,
                result_json TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tenant_id,idempotency_key), UNIQUE(tenant_id,run_id,tool_call_id)
            );
            CREATE INDEX IF NOT EXISTS idx_agent_tool_executions_run ON agent_tool_executions(tenant_id,run_id);
            CREATE TABLE IF NOT EXISTS agent_messages (
                id TEXT PRIMARY KEY, tenant_id TEXT, conversation_id TEXT NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE,
                run_id TEXT REFERENCES agent_runs(id) ON DELETE SET NULL,
                role TEXT NOT NULL CHECK(role IN ('user','assistant','tool')),
                content TEXT NOT NULL, citations_json TEXT NOT NULL DEFAULT '[]',
                sequence_no INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_kb_tenant ON knowledge_bases(tenant_id);
            CREATE INDEX IF NOT EXISTS idx_docs_kb ON documents(knowledge_base_id, tenant_id);
            CREATE INDEX IF NOT EXISTS idx_audit_tenant_time ON audit_logs(tenant_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_agent_runs_owner ON agent_runs(tenant_id,user_id,created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_agent_messages_conversation ON agent_messages(conversation_id,created_at);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_messages_sequence ON agent_messages(conversation_id,sequence_no);
            CREATE INDEX IF NOT EXISTS idx_tool_executions_tenant_time ON tool_executions(tenant_id,created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_tool_approvals_tenant_status ON tool_approvals(tenant_id,status,created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_feishu_user_mapping_open ON feishu_user_mappings(open_id,enabled);
            CREATE INDEX IF NOT EXISTS idx_feishu_chat_binding_chat ON feishu_chat_bindings(chat_id,enabled);
            CREATE INDEX IF NOT EXISTS idx_document_chunks_kb ON document_chunks(tenant_id,knowledge_base_id);
            CREATE INDEX IF NOT EXISTS idx_document_chunks_doc ON document_chunks(tenant_id,document_id,version);
            CREATE INDEX IF NOT EXISTS idx_model_usage_tenant_time ON model_usage(tenant_id,created_at DESC);
            """
        )
        # Upgrade databases created by earlier MVP commits in place.
        tenant_columns = {row[1] for row in db.execute("PRAGMA table_info(tenants)")}
        if "status" not in tenant_columns:
            db.execute("ALTER TABLE tenants ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        user_columns = {row[1] for row in db.execute("PRAGMA table_info(users)")}
        if "status" not in user_columns:
            db.execute("ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        delivery_columns = {row[1] for row in db.execute("PRAGMA table_info(feishu_message_deliveries)")}
        if "tenant_id" not in delivery_columns:
            db.execute("ALTER TABLE feishu_message_deliveries ADD COLUMN tenant_id TEXT")
        if "attempts" not in delivery_columns:
            db.execute("ALTER TABLE feishu_message_deliveries ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
        role_columns = {row[1] for row in db.execute("PRAGMA table_info(user_roles)")}
        if "tenant_id" not in role_columns:
            db.execute("ALTER TABLE user_roles ADD COLUMN tenant_id TEXT")
            db.execute("UPDATE user_roles SET tenant_id=(SELECT tenant_id FROM roles WHERE roles.id=user_roles.role_id)")
        kb_columns = {row[1] for row in db.execute("PRAGMA table_info(knowledge_bases)")}
        if "created_by" not in kb_columns:
            db.execute("ALTER TABLE knowledge_bases ADD COLUMN created_by TEXT REFERENCES users(id)")
        document_columns = {row[1] for row in db.execute("PRAGMA table_info(documents)")}
        if "created_by" not in document_columns:
            db.execute("ALTER TABLE documents ADD COLUMN created_by TEXT REFERENCES users(id)")
        chunk_columns = {row[1] for row in db.execute("PRAGMA table_info(document_chunks)")}
        if "page_start" not in chunk_columns:
            db.execute("ALTER TABLE document_chunks ADD COLUMN page_start INTEGER")
        if "page_end" not in chunk_columns:
            db.execute("ALTER TABLE document_chunks ADD COLUMN page_end INTEGER")
        step_columns = {row[1] for row in db.execute("PRAGMA table_info(agent_run_steps)")}
        if "tenant_id" not in step_columns:
            db.execute("ALTER TABLE agent_run_steps ADD COLUMN tenant_id TEXT")
            db.execute("UPDATE agent_run_steps SET tenant_id=(SELECT tenant_id FROM agent_runs WHERE agent_runs.id=agent_run_steps.run_id)")
        agent_message_columns = {row[1] for row in db.execute("PRAGMA table_info(agent_messages)")}
        if "tenant_id" not in agent_message_columns:
            db.execute("ALTER TABLE agent_messages ADD COLUMN tenant_id TEXT")
            db.execute("UPDATE agent_messages SET tenant_id=(SELECT tenant_id FROM agent_conversations WHERE agent_conversations.id=agent_messages.conversation_id)")
        columns = {row[1] for row in db.execute("PRAGMA table_info(documents)")}
        for name, declaration in (
            ("version", "INTEGER NOT NULL DEFAULT 1"),
            ("status", "TEXT NOT NULL DEFAULT 'indexed'"),
            ("checksum", "TEXT NOT NULL DEFAULT ''"),
            ("object_key", "TEXT NOT NULL DEFAULT ''"),
            ("chunk_count", "INTEGER NOT NULL DEFAULT 0"),
            ("index_error", "TEXT NOT NULL DEFAULT ''"),
        ):
            if name not in columns:
                db.execute(f"ALTER TABLE documents ADD COLUMN {name} {declaration}")
        message_columns = {row[1] for row in db.execute("PRAGMA table_info(agent_messages)")}
        if "sequence_no" not in message_columns:
            db.execute("ALTER TABLE agent_messages ADD COLUMN sequence_no INTEGER NOT NULL DEFAULT 0")
        run_columns = {row[1] for row in db.execute("PRAGMA table_info(agent_runs)")}
        if "agent_id" not in run_columns:
            db.execute("ALTER TABLE agent_runs ADD COLUMN agent_id TEXT REFERENCES agent_definitions(id) ON DELETE SET NULL")
        approval_columns = {row[1] for row in db.execute("PRAGMA table_info(tool_approvals)")}
        if "arguments_sha256" not in approval_columns:
            db.execute("ALTER TABLE tool_approvals ADD COLUMN arguments_sha256 TEXT NOT NULL DEFAULT ''")
        if "approver_user_id" not in approval_columns:
            db.execute("ALTER TABLE tool_approvals ADD COLUMN approver_user_id TEXT REFERENCES users(id)")
        tool_columns = {row[1] for row in db.execute("PRAGMA table_info(tool_definitions)")}
        if "risk_level" not in tool_columns:
            db.execute("ALTER TABLE tool_definitions ADD COLUMN risk_level TEXT NOT NULL DEFAULT 'LOW'")
            db.execute("UPDATE tool_definitions SET risk_level='HIGH' WHERE transport='mcp'")
        # WP11.6: endpoint health and circuit breaker state for remote MCP servers.
        server_columns = {row[1] for row in db.execute("PRAGMA table_info(mcp_servers)")}
        for name, declaration in (
            ("endpoint_health_status", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
            ("endpoint_last_checked_at", "REAL NOT NULL DEFAULT 0"),
            ("endpoint_last_error", "TEXT NOT NULL DEFAULT ''"),
            ("endpoint_consecutive_failures", "INTEGER NOT NULL DEFAULT 0"),
            ("endpoint_circuit_open_until", "REAL NOT NULL DEFAULT 0"),
            ("endpoint_discovered_tools", "TEXT NOT NULL DEFAULT '[]'"),
        ):
            if name not in server_columns:
                db.execute(f"ALTER TABLE mcp_servers ADD COLUMN {name} {declaration}")
        # WP11.4: the audit must record which tool version actually ran.
        execution_columns = {row[1] for row in db.execute("PRAGMA table_info(tool_executions)")}
        for name, declaration in (
            ("tool_version", "TEXT NOT NULL DEFAULT ''"),
            ("endpoint_url", "TEXT NOT NULL DEFAULT ''"),
        ):
            if name not in execution_columns:
                db.execute(f"ALTER TABLE tool_executions ADD COLUMN {name} {declaration}")
        for approval in db.execute("SELECT a.id,e.tenant_id,e.requested_by,e.agent_id,e.tool_id,e.tool_name,e.arguments_json FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id WHERE a.arguments_sha256='' AND a.status='pending'").fetchall():
            digest = snapshot_digest(approval["tenant_id"], approval["requested_by"], approval["agent_id"], approval["tool_id"], approval["tool_name"], json.loads(approval["arguments_json"]))
            db.execute("UPDATE tool_approvals SET arguments_sha256=? WHERE id=?", (digest, approval["id"]))
        for tenant in db.execute("SELECT id FROM tenants").fetchall():
            tenant_id = tenant["id"]
            role = db.execute("SELECT id FROM roles WHERE tenant_id=? AND name='admin'", (tenant_id,)).fetchone()
            if role is None:
                role_id = str(uuid.uuid4())
                db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'admin')", (role_id, tenant_id))
            else:
                role_id = role["id"]
            db.execute(
                "INSERT OR IGNORE INTO user_roles(user_id,role_id) "
                "SELECT id,? FROM users WHERE tenant_id=? ORDER BY created_at LIMIT 1",
                (role_id, tenant_id),
            )
            first_user = db.execute("SELECT id FROM users WHERE tenant_id=? ORDER BY created_at,id LIMIT 1", (tenant_id,)).fetchone()
            if first_user:
                seed_agent_platform(db, tenant_id, first_user["id"])
        db.commit()


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    tenant_id = None
    if _postgres_enabled() and request is not None:
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            from services.api.security import decode_token
            tenant_id = decode_token(authorization[7:].strip()).get("tenant")
    db = connect(tenant_id)
    try:
        yield db
    finally:
        db.close()

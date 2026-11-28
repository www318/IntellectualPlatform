from __future__ import annotations

import os
import json
import hashlib
import sqlite3
import uuid
import re
from pathlib import Path
from typing import Iterator
from services.agent_runtime.approval_gate import snapshot_digest

DATABASE_URL = os.getenv("IPX_DATABASE_URL", "sqlite:///./data/ipx.db")


def _postgres_enabled() -> bool:
    return DATABASE_URL.startswith(("postgresql://", "postgres://"))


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


class _PostgresConnection:
    """Thin DB-API compatibility layer for existing qmark-based service SQL."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, parameters=()):
        return self._connection.execute(_translate_sql(sql), parameters)

    def __getattr__(self, name):
        return getattr(self._connection, name)


def _database_path() -> str:
    if _postgres_enabled():
        return ""
    if not DATABASE_URL.startswith("sqlite:///"):
        raise RuntimeError("The MVP currently supports SQLite. PostgreSQL adapter is planned next.")
    path = DATABASE_URL.removeprefix("sqlite:///")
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
        connection = psycopg.connect(DATABASE_URL, row_factory=_postgres_row)
        # Every service connection is short-lived. A session-scoped setting keeps
        # tenant RLS active across the route's explicit transaction commits.
        if tenant_id:
            connection.execute("SELECT set_config('app.tenant_id', %s, false)", (tenant_id,))
        return _PostgresConnection(connection)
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
    db.execute("INSERT OR IGNORE INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled) VALUES(?,?,?,?,1)", (str(uuid.uuid4()), tenant_id, agent_id, tool_id))
    return agent_id


def initialize() -> None:
    with connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS tenants (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
                email TEXT NOT NULL, display_name TEXT NOT NULL, password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tenant_id, email)
            );
            CREATE TABLE IF NOT EXISTS knowledge_bases (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
                name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
                knowledge_base_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
                filename TEXT NOT NULL, media_type TEXT NOT NULL, content TEXT NOT NULL,
                byte_size INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'indexed', checksum TEXT NOT NULL DEFAULT '',
                object_key TEXT NOT NULL DEFAULT '',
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
            CREATE TABLE IF NOT EXISTS feishu_approval_cards (
                approval_id TEXT PRIMARY KEY REFERENCES tool_approvals(id) ON DELETE CASCADE,
                tenant_id TEXT NOT NULL REFERENCES tenants(id), approver_open_id TEXT NOT NULL,
                message_id TEXT NOT NULL, delivered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS feishu_message_deliveries (
                event_id TEXT PRIMARY KEY, message_id TEXT NOT NULL,
                request_uuid TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL CHECK(status IN ('STARTED','SENT','UNCERTAIN')),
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
                id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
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
                id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE,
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
            """
        )
        # Upgrade databases created by earlier MVP commits in place.
        columns = {row[1] for row in db.execute("PRAGMA table_info(documents)")}
        for name, declaration in (
            ("version", "INTEGER NOT NULL DEFAULT 1"),
            ("status", "TEXT NOT NULL DEFAULT 'indexed'"),
            ("checksum", "TEXT NOT NULL DEFAULT ''"),
            ("object_key", "TEXT NOT NULL DEFAULT ''"),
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


def get_db() -> Iterator[sqlite3.Connection]:
    db = connect()
    try:
        yield db
    finally:
        db.close()

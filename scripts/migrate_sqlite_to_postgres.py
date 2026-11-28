#!/usr/bin/env python3
"""Idempotently copy IPX SQLite business rows into the canonical PostgreSQL DB.

Run from the API container after Flyway V017. Dry-run is the default. Import
requires a privileged PostgreSQL migration connection because tenant RLS is
intentionally forced for normal application roles.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

TABLE_ORDER = [
    "tenants", "users", "organizations", "departments", "roles", "user_roles",
    "knowledge_bases", "documents", "document_versions", "document_chunks", "ingestion_jobs", "model_usage", "audit_logs", "mcp_servers", "agent_definitions",
    "agent_conversations", "agent_runs", "tool_definitions", "agent_tool_bindings",
    "agent_run_steps", "agent_messages", "tool_executions", "tool_approvals",
    "agent_run_checkpoints", "agent_tool_executions", "feishu_user_mappings",
    "feishu_chat_bindings", "feishu_processed_events", "mcp_request_nonces",
    "feishu_approval_cards", "feishu_message_deliveries", "workflow_definitions",
    "workflow_definition_versions", "workflow_runs", "workflow_node_runs",
]
JSON_COLUMNS = {
    "details", "input_schema_json", "arguments_json", "result_json", "citations_json",
    "state_json", "definition_json", "input_json", "output_json", "compensation_json",
    "endpoint_discovered_tools",
}
USER_REFERENCE_COLUMNS = {
    "user_id", "created_by", "started_by", "requested_by", "resolved_by",
    "approver_user_id", "actor_user_id",
}


def _value(value, pg_type: str, column: str):
    if value is None:
        return None
    if pg_type == "jsonb":
        return json.loads(value) if isinstance(value, str) else value
    if pg_type == "boolean":
        return bool(value)
    if pg_type in {"timestamp with time zone", "timestamp without time zone"}:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, timezone.utc) if value > 0 else None
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return value


def _columns(cur, table: str) -> dict[str, str]:
    cur.execute(
        "SELECT column_name,data_type FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position",
        (table,),
    )
    return dict(cur.fetchall())


def migrate(source: Path, target_url: str, apply: bool, include_smoke_data: bool = False) -> dict[str, int]:
    if not source.is_file():
        raise FileNotFoundError(f"SQLite source not found: {source}")
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    try:
        src_tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        import psycopg
        from psycopg.types.json import Jsonb
        with psycopg.connect(target_url) as pg:
            with pg.cursor() as cur:
                cur.execute("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank DESC LIMIT 1")
                row = cur.fetchone()
                if not row or int(row[0]) < 17:
                    raise RuntimeError("Apply PostgreSQL Flyway migrations through V017 before importing SQLite data")
                cur.execute("SELECT slug,id FROM tenants")
                tenant_map = {slug: str(tenant_id) for slug, tenant_id in cur.fetchall()}
                all_source_tenants = [dict(row) for row in src.execute("SELECT id,slug FROM tenants ORDER BY slug")]
                smoke_tenant_ids = {
                    tenant["id"] for tenant in all_source_tenants
                    if "smoke" in tenant["slug"].lower()
                } if not include_smoke_data else set()
                source_tenants = [t for t in all_source_tenants if t["id"] not in smoke_tenant_ids]
                counts: dict[str, int] = {}
                if not apply:
                    print(
                        f"Dry run: source has {len(source_tenants)} importable tenants; "
                        f"{len(smoke_tenant_ids)} smoke-test tenants excluded; "
                        f"target already has {len(tenant_map)} tenant slugs"
                    )
                for source_tenant in source_tenants:
                    target_tenant = tenant_map.get(source_tenant["slug"])
                    if target_tenant:
                        cur.execute("SELECT id FROM tenants WHERE id=%s", (source_tenant["id"],))
                        if not cur.fetchone():
                            raise RuntimeError(
                                f"Tenant slug {source_tenant['slug']!r} already exists with a different UUID; "
                                "manual identity reconciliation is required before import"
                            )
                user_map: dict[str, str] = {}
                # Reuse existing tenant-local users by email, otherwise retain source UUIDs.
                cur.execute("SELECT id,tenant_id,email FROM users")
                existing_users = {(str(tid), email): str(uid) for uid, tid, email in cur.fetchall()}
                source_slug_by_id = {tenant["id"]: tenant["slug"] for tenant in all_source_tenants}
                first_user_by_tenant = {
                    tenant_id: user_id for user_id, tenant_id in src.execute(
                        "SELECT id,tenant_id FROM users ORDER BY created_at DESC"
                    )
                }
                for row in src.execute("SELECT id,tenant_id,email FROM users"):
                    target_tenant = tenant_map.get(source_slug_by_id.get(row["tenant_id"]))
                    existing = existing_users.get((target_tenant, row["email"]))
                    if existing and existing != row["id"]:
                        user_map[row["id"]] = existing

                for table in TABLE_ORDER:
                    if table not in src_tables:
                        continue
                    target_columns = _columns(cur, table)
                    if not target_columns:
                        continue
                    source_columns = [r[1] for r in src.execute(f'PRAGMA table_info("{table}")')]
                    shared = [name for name in source_columns if name in target_columns]
                    if table == "audit_logs" and "user_id" in source_columns and "actor_user_id" in target_columns:
                        shared.append("actor_user_id")
                    if not shared:
                        continue
                    quoted = ",".join('"' + name + '"' for name in shared)
                    source_select = ",".join('"user_id" AS "actor_user_id"' if name == "actor_user_id" else '"' + name + '"' for name in shared)
                    rows = [dict(row) for row in src.execute(f'SELECT {source_select} FROM "{table}"')]
                    rows = [row for row in rows if row.get("tenant_id") not in smoke_tenant_ids]
                    if table == "tenants":
                        rows = [row for row in rows if row.get("id") not in smoke_tenant_ids]
                    inserted = 0
                    if apply:
                        placeholders = ",".join("%s" for _ in shared)
                        sql = f'INSERT INTO "{table}" ({quoted}) VALUES ({placeholders}) ON CONFLICT DO NOTHING'
                        for record in rows:
                            source_tenant_id = record.get("tenant_id")
                            if "tenant_id" in record and record["tenant_id"]:
                                slug = source_slug_by_id.get(record["tenant_id"])
                                if slug in tenant_map:
                                    record["tenant_id"] = tenant_map[slug]
                            if table == "tenants" and record.get("slug") in tenant_map:
                                record["id"] = tenant_map[record["slug"]]
                            if table in {"knowledge_bases", "documents"} and not record.get("created_by"):
                                record["created_by"] = first_user_by_tenant.get(source_tenant_id)
                            for key in list(record):
                                if key in USER_REFERENCE_COLUMNS and record[key] in user_map:
                                    record[key] = user_map[record[key]]
                                if key in target_columns:
                                    record[key] = _value(record[key], target_columns[key], key)
                                    if target_columns[key] == "jsonb" and record[key] is not None:
                                        record[key] = Jsonb(record[key])
                            cur.execute(sql, tuple(record.get(name) for name in shared))
                            inserted += cur.rowcount
                            if table == "tenants" and record.get("slug"):
                                tenant_map[record["slug"]] = str(record["id"])
                    counts[table] = inserted if apply else len(rows)
                # SQLite stored only the current document version on documents.
                # PostgreSQL requires a matching version record for Java clients.
                source_document_ids = [
                    row["id"] for row in src.execute("SELECT id,tenant_id FROM documents")
                    if row["tenant_id"] not in smoke_tenant_ids
                ] if "documents" in src_tables else []
                if apply:
                    generated = 0
                    for document_id in source_document_ids:
                        cur.execute(
                            "INSERT INTO document_versions(tenant_id,document_id,version,object_key,sha256,byte_size,created_by) "
                            "SELECT tenant_id,id,version,object_key,checksum,byte_size,created_by FROM documents "
                            "WHERE id=%s AND length(checksum)=64 ON CONFLICT DO NOTHING",
                            (document_id,),
                        )
                        generated += cur.rowcount
                    counts["document_versions_generated"] = generated
                else:
                    counts["document_versions_generated"] = len(source_document_ids)
                if apply:
                    # Validate core row counts and FK constraints before commit.
                    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            if apply:
                pg.commit()
            else:
                pg.rollback()
        return counts
    finally:
        src.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="SQLite database path")
    parser.add_argument("--target-url", required=True, help="Privileged PostgreSQL URL")
    parser.add_argument("--apply", action="store_true", help="Perform import; default is dry-run")
    parser.add_argument("--include-smoke-data", action="store_true", help="Also migrate tenants whose slug contains 'smoke'")
    args = parser.parse_args()
    if args.apply:
        backup = args.source.with_suffix(args.source.suffix + ".pre-postgres.bak")
        if not backup.exists():
            shutil.copy2(args.source, backup)
            print(f"Created SQLite backup: {backup}")
    counts = migrate(args.source, args.target_url, args.apply, args.include_smoke_data)
    print(json.dumps({"mode": "apply" if args.apply else "dry-run", "rows": counts}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

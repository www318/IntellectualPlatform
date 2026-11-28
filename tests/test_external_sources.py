"""外部知识源（RAGFlow）登记：默认关闭、幂等、租户隔离。"""
from __future__ import annotations

import uuid

from services.api import database, external_sources


def _tenant(db) -> str:
    tenant_id = str(uuid.uuid4())
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'T', ?)", (tenant_id, tenant_id))
    db.commit()
    return tenant_id


def test_disabled_by_default_writes_nothing(monkeypatch):
    monkeypatch.delenv("IPX_RAGFLOW_ENABLED", raising=False)
    database.initialize()
    db = database.connect()
    tenant_id = _tenant(db)
    tenant_db = database.connect(tenant_id)

    counters = external_sources.ensure_external_sources(tenant_db, tenant_id)

    assert counters == {"servers": 0, "tools": 0}
    assert tenant_db.execute("SELECT COUNT(*) AS c FROM mcp_servers").fetchone()["c"] == 0


def test_enabled_source_registers_one_server_and_tool(monkeypatch):
    monkeypatch.setenv("IPX_RAGFLOW_ENABLED", "true")
    monkeypatch.setenv("IPX_RAGFLOW_MCP_URL", "http://ragflow:9380/mcp")
    monkeypatch.setenv("IPX_RAGFLOW_AUTH_ENV", "IPX_RAGFLOW_TOKEN")
    monkeypatch.setenv("IPX_RAGFLOW_TOOL", "retrieval")
    database.initialize()
    db = database.connect()
    tenant_id = _tenant(db)
    tenant_db = database.connect(tenant_id)

    counters = external_sources.ensure_external_sources(tenant_db, tenant_id)

    assert counters == {"servers": 1, "tools": 1}
    server = tenant_db.execute("SELECT name,endpoint_url,auth_env FROM mcp_servers").fetchone()
    assert dict(server) == {
        "name": "ragflow",
        "endpoint_url": "http://ragflow:9380/mcp",
        "auth_env": "IPX_RAGFLOW_TOKEN",
    }
    tool = tenant_db.execute("SELECT name,transport,remote_name FROM tool_definitions").fetchone()
    assert dict(tool) == {"name": "ragflow__retrieval", "transport": "mcp", "remote_name": "retrieval"}


def test_registration_is_idempotent(monkeypatch):
    monkeypatch.setenv("IPX_RAGFLOW_ENABLED", "true")
    monkeypatch.setenv("IPX_RAGFLOW_MCP_URL", "http://ragflow:9380/mcp")
    database.initialize()
    db = database.connect()
    tenant_id = _tenant(db)
    tenant_db = database.connect(tenant_id)

    external_sources.ensure_external_sources(tenant_db, tenant_id)
    second = external_sources.ensure_external_sources(tenant_db, tenant_id)

    assert second == {"servers": 0, "tools": 0}
    assert tenant_db.execute("SELECT COUNT(*) AS c FROM mcp_servers").fetchone()["c"] == 1
    assert tenant_db.execute("SELECT COUNT(*) AS c FROM tool_definitions").fetchone()["c"] == 1


def test_enabled_without_url_is_skipped(monkeypatch):
    monkeypatch.setenv("IPX_RAGFLOW_ENABLED", "true")
    monkeypatch.delenv("IPX_RAGFLOW_MCP_URL", raising=False)
    database.initialize()
    db = database.connect()
    tenant_id = _tenant(db)
    tenant_db = database.connect(tenant_id)

    assert external_sources.ensure_external_sources(tenant_db, tenant_id) == {"servers": 0, "tools": 0}
    assert tenant_db.execute("SELECT COUNT(*) AS c FROM mcp_servers").fetchone()["c"] == 0

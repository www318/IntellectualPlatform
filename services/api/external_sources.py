"""配置驱动的外部知识源注册（当前为 RAGFlow）。

RAGFlow 以 MCP Server 的形式暴露检索能力，因此平台侧只需要在
``mcp_servers`` / ``tool_definitions`` 里登记一个端点与一个检索工具，
Agent 绑定后即可通过既有 MCP Gateway 调用，不需要新增一条检索链路。

默认关闭：未设置 ``IPX_RAGFLOW_ENABLED=true`` 时本模块不写任何数据。
"""
from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass

logger = logging.getLogger("ipx.external_sources")

TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "需要在外部知识库检索的问题"},
    },
    "required": ["query"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class ExternalSource:
    name: str
    endpoint_url: str
    auth_env: str
    tool_name: str


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def configured_sources() -> list[ExternalSource]:
    """读取环境配置；未启用或缺少 URL 时返回空列表。"""
    if not _truthy(os.getenv("IPX_RAGFLOW_ENABLED", "false")):
        return []
    url = os.getenv("IPX_RAGFLOW_MCP_URL", "").strip()
    if not url:
        logger.warning("IPX_RAGFLOW_ENABLED is set but IPX_RAGFLOW_MCP_URL is empty; skipping RAGFlow")
        return []
    tool_name = os.getenv("IPX_RAGFLOW_TOOL", "retrieval").strip() or "retrieval"
    return [
        ExternalSource(
            name="ragflow",
            endpoint_url=url,
            auth_env=os.getenv("IPX_RAGFLOW_AUTH_ENV", "").strip(),
            tool_name=tool_name,
        )
    ]


def ensure_external_sources(db, tenant_id: str) -> dict[str, int]:
    """为一个租户幂等登记外部知识源；返回新建数量。"""
    counters = {"servers": 0, "tools": 0}
    for source in configured_sources():
        try:
            server = db.execute(
                "SELECT id FROM mcp_servers WHERE tenant_id=? AND name=?",
                (tenant_id, source.name),
            ).fetchone()
            if server is None:
                server_id = str(uuid.uuid4())
                db.execute(
                    "INSERT INTO mcp_servers(id,tenant_id,name,endpoint_url,auth_env) VALUES(?,?,?,?,?)",
                    (server_id, tenant_id, source.name, source.endpoint_url, source.auth_env),
                )
                counters["servers"] += 1
            else:
                server_id = str(server["id"])

            tool_name = f"{source.name}__{source.tool_name}"
            existing = db.execute(
                "SELECT 1 FROM tool_definitions WHERE tenant_id=? AND name=? AND version='1.0.0'",
                (tenant_id, tool_name),
            ).fetchone()
            if existing is None:
                db.execute(
                    "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,"
                    "transport,server_id,remote_name) VALUES(?,?,?,'1.0.0',?,?,'mcp',?,?)",
                    (
                        str(uuid.uuid4()), tenant_id, tool_name,
                        f"External retrieval through {source.name}",
                        TOOL_SCHEMA, server_id, source.tool_name,
                    ),
                )
                counters["tools"] += 1
            db.commit()
        except Exception as error:
            db.rollback()
            logger.warning("could not register external source %s for tenant %s: %s", source.name, tenant_id, error)
    return counters


def ensure_all_tenants() -> dict[str, int]:
    """启动期入口：为每个租户登记一次，任何失败都不阻断 API 启动。"""
    totals = {"servers": 0, "tools": 0}
    if not configured_sources():
        return totals
    from services.api.database import connect

    try:
        with connect() as admin:
            tenants = [str(row["id"]) for row in admin.execute("SELECT id FROM tenants").fetchall()]
    except Exception as error:
        logger.warning("could not list tenants for external source registration: %s", error)
        return totals
    for tenant_id in tenants:
        try:
            db = connect(tenant_id)
            try:
                counters = ensure_external_sources(db, tenant_id)
            finally:
                db.close()
            for key, value in counters.items():
                totals[key] += value
        except Exception:
            logger.exception("external source registration failed for tenant %s", tenant_id)
    if any(totals.values()):
        logger.info("registered external knowledge sources: %s", totals)
    return totals

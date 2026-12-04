"""Batch 3 · P2：安全回归矩阵——把隔离/鉴权约定固化成可持续回归。

持续集成入口：

    python -m pytest tests/context_security/ -q -m security   # 只跑安全套件
    python -m pytest tests/context_security/ -q               # 全部（含无标记）

矩阵分三层：
1. RLS 配置矩阵：记忆域全部表必须 RLS+FORCE+策略（配置回归）；
2. RLS 行为矩阵：运行时角色裸查询跨租户不可见（行为回归）；
3. 鉴权矩阵：治理面/内部面的匿名、用户、管理员、服务身份分离（授权回归）。
"""
from __future__ import annotations

import json
import uuid

import pytest
from testlib import issue_token, register_account, runtime_connection

from services.api import database

pytestmark = pytest.mark.security

MEMORY_DOMAIN_TABLES = (
    "facts",
    "fact_evidence",
    "fact_candidates",
    "memory_candidates",
    "fact_conflicts",
    "agent_memories",
    "conversation_summaries",
    "entities",
    "entity_aliases",
    "entity_alias_evidence",
    "entity_relations",
    "outbox_events",
)


def _runtime_rows(tenant_id: str, sql: str) -> list[dict]:
    with runtime_connection() as runtime:
        runtime.execute("SELECT set_config('app.tenant_id', %s::text, false)", (str(tenant_id),))
        runtime.commit()
        cursor = runtime.execute(sql)
        columns = [description.name for description in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


# ---------------------------------------------------------------- 1. RLS 配置矩阵


def test_rls_config_matrix_all_memory_tables():
    rows = _runtime_rows(
        str(uuid.uuid4()),
        "SELECT c.relname AS name, c.relrowsecurity AS rls, c.relforcerowsecurity AS forced, "
        "(SELECT count(*) FROM pg_policies p WHERE p.tablename=c.relname) AS policies "
        "FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname='public' AND c.relkind='r'",
    )
    state = {row["name"]: row for row in rows}
    for table in MEMORY_DOMAIN_TABLES:
        assert table in state, f"missing table {table}"
        assert bool(state[table]["rls"]), f"{table} missing RLS"
        assert bool(state[table]["forced"]), f"{table} missing FORCE RLS"
        assert int(state[table]["policies"]) >= 1, f"{table} missing tenant policy"


# ---------------------------------------------------------------- 2. RLS 行为矩阵


def test_rls_behavior_matrix_bare_selects_are_tenant_scoped():
    from services.agent_runtime.memory import store_memory

    account_a = register_account("Matrix Tenant A")
    account_b = register_account("Matrix Tenant B")
    seeds = {}
    for tag, account in (("A", account_a), ("B", account_b)):
        tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
        db = database.connect(tenant_id)
        memory_id = store_memory(db, tenant_id, user_id, f"{tag} 的记忆", kind="user")
        db.execute(
            "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term')",
            (str(uuid.uuid4()), tenant_id, f"{tag}实体"),
        )
        db.commit()
        db.close()
        seeds[tag] = tenant_id
        assert memory_id

    for tag in ("A", "B"):
        own, other = seeds[tag], seeds["B" if tag == "A" else "A"]
        memory_rows = _runtime_rows(own, "SELECT tenant_id FROM agent_memories")
        entity_rows = _runtime_rows(own, "SELECT tenant_id FROM entities")
        for rows in (memory_rows, entity_rows):
            assert rows, f"{tag} rows missing"
            tenants = {str(row["tenant_id"]) for row in rows}
            assert own in tenants
            assert other not in tenants, f"{tag} saw cross-tenant rows"


# ---------------------------------------------------------------- 3. 鉴权矩阵


def test_authz_matrix_service_tenant_and_admin_are_separated(monkeypatch):
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "matrix-internal-secret")
    from fastapi.testclient import TestClient

    from services.api.internal_auth import signed_headers
    from services.api.main import app

    account = register_account("Matrix Authz Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    stranger = str(uuid.uuid4())
    admin_token = issue_token(user_id, tenant_id)
    user_token = issue_token(stranger, tenant_id)

    with TestClient(app) as client:
        # 匿名：治理面直接被认证层拒绝。
        anonymous = client.get("/api/context/candidates/facts")
        assert anonymous.status_code in (401, 403)

        # 普通用户：治理面 403（且被安全审计记录）。
        denied = client.get(
            "/api/context/candidates/facts", headers={"Authorization": f"Bearer {user_token}"},
        )
        assert denied.status_code == 403

        # 管理员：200。
        allowed = client.get(
            "/api/context/candidates/facts", headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert allowed.status_code == 200

        # 内部面：无签名 403；合法服务签名 202；普通 Bearer 也不能冒充内部面。
        payload = {"tenant_id": tenant_id, "user_id": user_id, "run_id": str(uuid.uuid4())}
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        unsigned = client.post("/internal/context/extractions", content=raw,
                               headers={"content-type": "application/json"})
        bearer_only = client.post("/internal/context/extractions", content=raw, headers={
            "content-type": "application/json",
            "Authorization": f"Bearer {admin_token}",
        })
        assert unsigned.status_code == 403
        assert bearer_only.status_code == 403

        headers = signed_headers("POST", "/internal/context/extractions", tenant_id=tenant_id, body=raw)
        headers["content-type"] = "application/json"
        signed = client.post("/internal/context/extractions", content=raw, headers=headers)
        assert signed.status_code == 202

    # 管理员之外的拒绝已被审计。
    db = database.connect(tenant_id)
    try:
        events = db.execute(
            "SELECT COUNT(*) AS n FROM audit_logs WHERE action='security.admin_access_denied' "
            "AND tenant_id=?",
            (tenant_id,),
        ).fetchone()
        assert int(events["n"]) >= 1
    finally:
        db.close()

"""调用级上下文快照：保存、读取、保留策略与发送前预览。"""
from __future__ import annotations

import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import register_account, runtime_app_connection, runtime_connection
from services.api import database
from services.api.main import app
from services.context_engine.attachments import normalize_attachments
from services.context_engine.snapshots import (
    build_items,
    build_snapshot,
    list_snapshots,
    load_snapshot,
    load_snapshot_item,
    purge_expired_contents,
    save_snapshot,
)


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _tenant(account: dict) -> str:
    return account["user"]["tenant_id"]


@pytest.fixture()
def account():
    return register_account("Snapshot Tenant")


def _make_snapshot(db, tenant_id: str, user_id: str, run_id: str) -> dict:
    attachments = normalize_attachments(
        {
            "attachments": [
                {
                    "id": "att-1",
                    "kind": "file",
                    "label": "需求说明.md",
                    "content": "把登录页错误提示改成中文。",
                    "origin": "disk",
                }
            ]
        }
    )
    items = build_items(
        {"sections": [{"section": "conventions", "items": 2, "tokens": 120, "chars": 400}]},
        attachments,
    )
    snapshot = build_snapshot(
        items=items,
        model="doubao-pro-32k",
        limits={"context_window": 32_768, "max_output": 8_192, "safe_margin": 1_024},
        phase="answer",
        measured_tokens=9_000,
        budget_tokens=23_552,
        truncated=True,
    )
    return save_snapshot(db, tenant_id=tenant_id, user_id=user_id, run_id=run_id, snapshot=snapshot)


def test_snapshot_roundtrip_keeps_receipts_and_body_separately(account):
    db = database.connect(_tenant(account))
    run_id = str(uuid.uuid4())
    try:
        summary = _make_snapshot(db, _tenant(account), account["user"]["id"], run_id)
        assert summary["included_count"] == 2
        assert summary["coverage"] == "model_request"

        rows = list_snapshots(db, _tenant(account), run_id)
        assert len(rows) == 1
        assert rows[0]["estimated_input_tokens"] == 9_000
        assert rows[0]["truncated"] is True

        snapshot = load_snapshot(db, _tenant(account), run_id, summary["snapshot_id"])
        assert snapshot is not None
        kinds = [item["kind"] for item in snapshot["items"]]
        assert kinds == ["convention", "file"]
        # 自动来源只留元信息；用户附件在保留期内可恢复正文。
        convention = snapshot["items"][0]
        attachment = snapshot["items"][1]
        assert convention["content"] is None
        assert convention["source_version"] == ""
        assert attachment["content"] == "把登录页错误提示改成中文。"
        assert attachment["content_hash"].startswith("sha256:")
        assert attachment["bytes"] == len("把登录页错误提示改成中文。".encode())

        single = load_snapshot_item(
            db, _tenant(account), run_id, summary["snapshot_id"], attachment["item_id"]
        )
        assert single is not None and single["content"] == attachment["content"]
    finally:
        db.close()


def test_snapshot_is_scoped_to_tenant_and_run(account):
    db = database.connect(_tenant(account))
    run_id = str(uuid.uuid4())
    try:
        summary = _make_snapshot(db, _tenant(account), account["user"]["id"], run_id)
        assert load_snapshot(db, _tenant(account), str(uuid.uuid4()), summary["snapshot_id"]) is None
        # 换 run 也读不到：快照按 run 归属，不能靠 snapshot_id 横向遍历。
        assert list_snapshots(db, _tenant(account), str(uuid.uuid4())) == []
    finally:
        db.close()


def test_retention_zero_keeps_metadata_only(account, monkeypatch):
    monkeypatch.setenv("IPX_CONTEXT_SNAPSHOT_RETENTION_DAYS", "0")
    db = database.connect(_tenant(account))
    run_id = str(uuid.uuid4())
    try:
        summary = _make_snapshot(db, _tenant(account), account["user"]["id"], run_id)
        snapshot = load_snapshot(db, _tenant(account), run_id, summary["snapshot_id"])
        assert snapshot is not None
        attachment = [item for item in snapshot["items"] if item["kind"] == "file"][0]
        # 不保留正文时必须明确为空，UI 不能拿当前文件冒充。
        assert attachment["content"] is None
        assert attachment["content_hash"].startswith("sha256:")
    finally:
        db.close()


def test_preview_reports_receipts_without_creating_a_run(account):
    with TestClient(app) as client:
        response = client.post(
            "/api/chat/context/preview",
            json={
                "question": "检查这次修改是否有问题",
                "model": "doubao-pro-32k",
                "context": {
                    "version": 1,
                    "draft_revision": 3,
                    "attachments": [
                        {
                            "id": "att-1",
                            "kind": "selection",
                            "label": "src/app.ts:20-60",
                            "relative_path": "src/app.ts",
                            "line_range": {"start": 20, "end": 60},
                            "content": "const answer = 42;",
                            "origin": "editor_buffer",
                        }
                    ],
                },
            },
            headers=_headers(account),
        )
    assert response.status_code == 200
    body = response.json()
    assert body["draft_revision"] == 3
    assert body["coverage"] == "user_attachments_only"
    assert body["blockers"] == []
    assert body["attachments"][0]["status"] == "included"
    assert body["attachments"][0]["included_ranges"] == [{"start": 20, "end": 60}]
    assert body["limits"]["known"] is True
    assert body["expires_at"]


def test_preview_blocks_attachments_over_the_transfer_limit(account):
    with TestClient(app) as client:
        response = client.post(
            "/api/chat/context/preview",
            json={
                "question": "看看这些材料",
                "context": {
                    "attachments": [
                        {
                            "id": f"att-{index}",
                            "kind": "file",
                            "label": f"big-{index}.txt",
                            "content": "a" * 30_000,
                        }
                        for index in range(3)
                    ]
                },
            },
            headers=_headers(account),
        )
    assert response.status_code == 413
    detail = response.json()["detail"]
    assert detail["code"] == "CONTEXT_TOO_LARGE"


def test_preview_rejects_binary_content(account):
    with TestClient(app) as client:
        response = client.post(
            "/api/chat/context/preview",
            json={
                "question": "看这个",
                "context": {
                    "attachments": [
                        {"id": "att-1", "kind": "file", "label": "a.bin", "content": "a\u0000b"}
                    ]
                },
            },
            headers=_headers(account),
        )
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "CONTEXT_TOO_LARGE"


def test_snapshot_item_body_can_be_paged(account):
    db = database.connect(_tenant(account))
    run_id = str(uuid.uuid4())
    try:
        summary = _make_snapshot(db, _tenant(account), account["user"]["id"], run_id)
        snapshot = load_snapshot(db, _tenant(account), run_id, summary["snapshot_id"])
        attachment = [item for item in snapshot["items"] if item["kind"] == "file"][0]
        full = attachment["content"]

        page = load_snapshot_item(
            db, _tenant(account), run_id, summary["snapshot_id"], attachment["item_id"],
            offset=2, limit=4,
        )
        assert page is not None
        assert page["content"] == full[2:6]
        assert page["content_offset"] == 2
        assert page["content_total_chars"] == len(full)
        assert page["has_more"] is True
    finally:
        db.close()


def test_purge_only_clears_expired_bodies(account):
    db = database.connect(_tenant(account))
    run_id = str(uuid.uuid4())
    try:
        summary = _make_snapshot(db, _tenant(account), account["user"]["id"], run_id)
        snapshot = load_snapshot(db, _tenant(account), run_id, summary["snapshot_id"])
        attachment = [item for item in snapshot["items"] if item["kind"] == "file"][0]
        assert attachment["content"] is not None

        # 只让用户附件那一行到期：自动来源本来就没有正文。
        db.execute(
            "UPDATE context_snapshot_items SET content_retained_until=now() - interval '1 day' "
            "WHERE tenant_id=? AND snapshot_id=? AND kind='file'",
            (_tenant(account), summary["snapshot_id"]),
        )
        db.commit()

        dry = purge_expired_contents(db, apply=False)
        assert dry["expired"] >= 1 and dry["purged"] == 0

        applied = purge_expired_contents(db, apply=True)
        assert applied["purged"] >= 1

        after = load_snapshot(db, _tenant(account), run_id, summary["snapshot_id"])
        item = [entry for entry in after["items"] if entry["kind"] == "file"][0]
        # 元信息与摘要保留，正文不再可恢复。
        assert item["content"] is None
        assert item["content_hash"].startswith("sha256:")
        assert item["bytes"] > 0
    finally:
        db.close()


# ---------------------------------------------------------------------------
# V152：三张租户表补 RLS + 补 ipx_app 授权 + 跨租户清理函数。
#
# 测试套件默认以超级用户连接（旁路 RLS 便于布置数据），所以隔离必须切到运行时
# 角色 ipx_app 来验证：``runtime_connection`` 是裸 psycopg 连接，``runtime_app_connection``
# 套了服务层的 ``?`` 占位符与字典行。
# ---------------------------------------------------------------------------

_TENANT_TABLES = ("context_snapshots", "context_snapshot_items", "agent_skill_bindings")


def _bind_skill(db, tenant_id: str) -> str:
    binding_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_skill_bindings(id,tenant_id,agent_id,skill_id,version,enabled) "
        "VALUES(?,?,?,?,1,TRUE)",
        (binding_id, tenant_id, str(uuid.uuid4()), str(uuid.uuid4())),
    )
    db.commit()
    return binding_id


def _seed_tenant_rows(account: dict) -> dict:
    """给一个租户各布置一行快照、快照条目、技能绑定与 nonce。"""
    tenant_id, user_id = _tenant(account), account["user"]["id"]
    nonce = f"nonce-{uuid.uuid4().hex}"
    db = database.connect(tenant_id)
    try:
        summary = _make_snapshot(db, tenant_id, user_id, str(uuid.uuid4()))
        binding_id = _bind_skill(db, tenant_id)
        db.execute(
            "INSERT INTO internal_request_nonces(nonce,tenant_id,method,path) "
            "VALUES(?,?,'POST','/internal/context/facts/extract')",
            (nonce, tenant_id),
        )
        db.commit()
    finally:
        db.close()
    return {
        "tenant_id": tenant_id,
        "snapshot_id": summary["snapshot_id"],
        "binding_id": binding_id,
        "nonce": nonce,
    }


def _seed_expired_snapshot(account: dict) -> str:
    """一份正文已到保留期的快照；返回 snapshot_id。"""
    tenant_id, user_id = _tenant(account), account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        summary = _make_snapshot(db, tenant_id, user_id, str(uuid.uuid4()))
        db.execute(
            "UPDATE context_snapshot_items SET content_retained_until=now() - interval '1 day' "
            "WHERE tenant_id=? AND snapshot_id=? AND kind='file'",
            (tenant_id, summary["snapshot_id"]),
        )
        db.commit()
    finally:
        db.close()
    return summary["snapshot_id"]


def _expired_bodies_left() -> int:
    db = database.connect()
    try:
        return int(
            db.execute(
                "SELECT count(*) FROM context_snapshot_items "
                "WHERE content IS NOT NULL AND content_retained_until IS NOT NULL "
                "AND content_retained_until <= now()"
            ).fetchone()[0]
        )
    finally:
        db.close()


def test_rls_hides_every_tenant_row_without_a_context():
    """不带租户上下文时三张表都读不到行（fail-closed）。"""
    rows = [
        _seed_tenant_rows(register_account("Snapshot RLS Tenant A")),
        _seed_tenant_rows(register_account("Snapshot RLS Tenant B")),
    ]
    assert len({entry["tenant_id"] for entry in rows}) == 2

    with runtime_connection() as runtime:
        for table in _TENANT_TABLES:
            assert runtime.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table
        # internal_request_nonces 按设计不加 RLS：跨租户防重放与清理必须看得见。
        assert runtime.execute("SELECT count(*) FROM internal_request_nonces").fetchone()[0] == 2


def test_rls_scopes_rows_to_the_connected_tenant():
    """带租户上下文也只能读到本租户的行，即使 SQL 不写 tenant_id 过滤。"""
    rows = [
        _seed_tenant_rows(register_account("Snapshot RLS Tenant A")),
        _seed_tenant_rows(register_account("Snapshot RLS Tenant B")),
    ]

    with runtime_connection() as runtime:
        for entry in rows:
            runtime.execute(
                "SELECT set_config('app.tenant_id', %s::text, false)", (entry["tenant_id"],)
            )
            runtime.commit()
            for table in _TENANT_TABLES:
                visible = {
                    row[0]
                    for row in runtime.execute(
                        f"SELECT DISTINCT tenant_id::text FROM {table}"
                    ).fetchall()
                }
                assert visible == {entry["tenant_id"]}, table
            # 拿着另一个租户的主键也查不到。
            other = next(item for item in rows if item is not entry)
            assert runtime.execute(
                "SELECT count(*) FROM agent_skill_bindings WHERE id=%s", (other["binding_id"],)
            ).fetchone()[0] == 0


def test_runtime_role_can_read_and_write_bindings_and_nonces():
    """V102/V100 缺的 GRANT：ipx_app 角色下两张表可读写。"""
    account = register_account("Snapshot Grant Tenant")
    other = register_account("Snapshot Grant Other")
    tenant_id, other_tenant_id = _tenant(account), _tenant(other)

    with runtime_app_connection() as db:
        db.set_tenant_context(tenant_id)
        binding_id = _bind_skill(db, tenant_id)
        db.execute(
            "UPDATE agent_skill_bindings SET enabled=?,version=? WHERE id=? AND tenant_id=?",
            (False, 3, binding_id, tenant_id),
        )
        row = db.execute(
            "SELECT enabled,version FROM agent_skill_bindings WHERE id=? AND tenant_id=?",
            (binding_id, tenant_id),
        ).fetchone()
        assert row["enabled"] is False and int(row["version"]) == 3

        # WITH CHECK：不能顶着当前租户上下文写另一个租户的行。
        with pytest.raises(psycopg.Error):
            db.execute(
                "INSERT INTO agent_skill_bindings(id,tenant_id,agent_id,skill_id,version,enabled) "
                "VALUES(?,?,?,?,1,TRUE)",
                (str(uuid.uuid4()), other_tenant_id, str(uuid.uuid4()), str(uuid.uuid4())),
            )
        db.rollback()

        db.execute("DELETE FROM agent_skill_bindings WHERE id=? AND tenant_id=?", (binding_id, tenant_id))
        assert db.execute(
            "SELECT count(*) FROM agent_skill_bindings WHERE id=?", (binding_id,)
        ).fetchone()[0] == 0
        db.commit()

    # nonce 是全局表：认领（INSERT ... ON CONFLICT）、读取与清理都不需要租户上下文。
    with runtime_app_connection() as db:
        nonce = f"nonce-{uuid.uuid4().hex}"
        claimed = db.execute(
            "INSERT INTO internal_request_nonces(nonce,tenant_id,method,path) "
            "VALUES(?,?,'POST','/internal/context/facts/extract') "
            "ON CONFLICT (nonce) DO NOTHING RETURNING nonce",
            (nonce, tenant_id),
        ).fetchone()
        assert claimed is not None
        replay = db.execute(
            "INSERT INTO internal_request_nonces(nonce,tenant_id,method,path) "
            "VALUES(?,?,'POST','/internal/context/facts/extract') "
            "ON CONFLICT (nonce) DO NOTHING RETURNING nonce",
            (nonce, other_tenant_id),
        ).fetchone()
        assert replay is None
        assert db.execute(
            "SELECT count(*) FROM internal_request_nonces WHERE nonce=?", (nonce,)
        ).fetchone()[0] == 1
        db.execute("DELETE FROM internal_request_nonces WHERE nonce=?", (nonce,))
        db.commit()
        assert db.execute(
            "SELECT count(*) FROM internal_request_nonces WHERE nonce=?", (nonce,)
        ).fetchone()[0] == 0


def test_purge_clears_expired_bodies_on_any_connection():
    """清理函数跨租户执行：带与不带租户上下文的连接都必须真的清掉过期正文。"""
    account_a = register_account("Snapshot Purge Tenant A")
    account_b = register_account("Snapshot Purge Tenant B")

    # 无租户上下文（scripts/purge_context_snapshots.py 的调用方式）。
    _seed_expired_snapshot(account_a)
    _seed_expired_snapshot(account_b)
    assert _expired_bodies_left() == 2
    with runtime_app_connection() as db:
        assert purge_expired_contents(db, apply=False) == {"expired": 2, "purged": 0}
        assert _expired_bodies_left() == 2
        assert purge_expired_contents(db, apply=True) == {"expired": 2, "purged": 2}
    assert _expired_bodies_left() == 0

    # 带租户上下文：直接 UPDATE 被 RLS 钳在本租户（只清得掉自己的那一行），
    # SECURITY DEFINER 函数则跨租户清掉全部过期正文。
    _seed_expired_snapshot(account_a)
    _seed_expired_snapshot(account_b)
    with runtime_app_connection() as db:
        db.set_tenant_context(_tenant(account_a))
        scoped = db.execute(
            "UPDATE context_snapshot_items SET content=NULL "
            "WHERE content IS NOT NULL AND content_retained_until IS NOT NULL "
            "AND content_retained_until <= now()"
        )
        assert scoped.rowcount == 1
        db.rollback()
        assert _expired_bodies_left() == 2
        assert purge_expired_contents(db, apply=True) == {"expired": 2, "purged": 2}
    assert _expired_bodies_left() == 0

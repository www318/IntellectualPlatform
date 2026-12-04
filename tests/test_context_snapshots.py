"""调用级上下文快照：保存、读取、保留策略与发送前预览。"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import register_account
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

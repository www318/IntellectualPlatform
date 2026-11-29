"""Agent 工作区：路径隔离、配额、快照与回收。

工作区的安全边界是"写得进去但不能越界"，所以这里既测正常读写，也测穿越与
符号链接逃逸——这两类如果只靠前端校验，等于没有校验。
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import register_account
from services.api.main import app


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _workspace(client: TestClient, account: dict, **body) -> str:
    response = client.post("/api/workspaces", json={"name": "dev", **body}, headers=_headers(account))
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _write(client: TestClient, account: dict, workspace_id: str, path: str, content: str):
    return client.post(f"/api/workspaces/{workspace_id}/files",
                       json={"path": path, "content": content}, headers=_headers(account))


def test_workspace_read_write_and_listing(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_WORKSPACE_ROOT", str(tmp_path))
    account = register_account("Workspace Tenant")
    with TestClient(app) as client:
        workspace_id = _workspace(client, account)
        assert _write(client, account, workspace_id, "notes/a.md", "hello").status_code == 201

        read = client.get(f"/api/workspaces/{workspace_id}/files/content",
                          params={"path": "notes/a.md"}, headers=_headers(account))
        assert read.status_code == 200
        assert read.json()["content"] == "hello"
        assert read.json()["encoding"] == "utf8"

        listing = client.get(f"/api/workspaces/{workspace_id}/files", headers=_headers(account))
        assert listing.status_code == 200
        assert [entry["path"] for entry in listing.json()["entries"]] == ["notes"]
        assert listing.json()["files"] == 1

        detail = client.get(f"/api/workspaces/{workspace_id}", params={"path": "notes"},
                            headers=_headers(account))
        assert detail.status_code == 200
        assert detail.json()["entries"][0]["path"] == "notes/a.md"

        listed = client.get("/api/workspaces", headers=_headers(account))
        assert [item["id"] for item in listed.json()] == [workspace_id]


def test_workspace_rejects_path_traversal(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_WORKSPACE_ROOT", str(tmp_path))
    account = register_account("Workspace Tenant")
    with TestClient(app) as client:
        workspace_id = _workspace(client, account)
        for bad in ("../escape.txt", "/etc/passwd", "notes/../../escape.txt", "..\\escape.txt"):
            response = _write(client, account, workspace_id, bad, "x")
            assert response.status_code == 400, bad
        assert not (tmp_path / "escape.txt").exists()


def test_workspace_rejects_symlink_escape(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_WORKSPACE_ROOT", str(tmp_path))
    account = register_account("Workspace Tenant")
    outside = tmp_path / "outside"
    outside.mkdir()
    with TestClient(app) as client:
        workspace_id = _workspace(client, account)
        root = tmp_path / account["user"]["tenant_id"] / workspace_id
        root.mkdir(parents=True, exist_ok=True)
        os.symlink(outside, root / "escape")
        response = _write(client, account, workspace_id, "escape/leak.txt", "x")
        assert response.status_code == 400
        assert not (outside / "leak.txt").exists()


def test_workspace_file_quota(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("IPX_WORKSPACE_MAX_FILES", "2")
    account = register_account("Workspace Tenant")
    with TestClient(app) as client:
        workspace_id = _workspace(client, account)
        assert _write(client, account, workspace_id, "a.txt", "a").status_code == 201
        assert _write(client, account, workspace_id, "b.txt", "b").status_code == 201
        blocked = _write(client, account, workspace_id, "c.txt", "c")
        assert blocked.status_code == 400
        assert "quota" in blocked.json()["detail"]


def test_workspace_byte_quota(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("IPX_WORKSPACE_MAX_BYTES", "16")
    account = register_account("Workspace Tenant")
    with TestClient(app) as client:
        workspace_id = _workspace(client, account)
        assert _write(client, account, workspace_id, "a.txt", "0123456789").status_code == 201
        blocked = _write(client, account, workspace_id, "b.txt", "0123456789")
        assert blocked.status_code == 400
        assert "quota" in blocked.json()["detail"]


def test_workspace_snapshot_and_restore(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_WORKSPACE_ROOT", str(tmp_path))
    account = register_account("Workspace Tenant")
    with TestClient(app) as client:
        workspace_id = _workspace(client, account)
        assert _write(client, account, workspace_id, "keep.txt", "v1").status_code == 201
        snapshot = client.post(f"/api/workspaces/{workspace_id}/snapshot", headers=_headers(account))
        assert snapshot.status_code == 201
        assert snapshot.json()["bytes"] > 0

        assert _write(client, account, workspace_id, "later.txt", "v2").status_code == 201
        restored = client.post(f"/api/workspaces/{workspace_id}/restore", headers=_headers(account))
        assert restored.status_code == 200
        assert restored.json()["files"] == 1

        gone = client.get(f"/api/workspaces/{workspace_id}/files/content",
                          params={"path": "later.txt"}, headers=_headers(account))
        assert gone.status_code == 404


def test_workspace_gc_removes_expired_directories(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_WORKSPACE_ROOT", str(tmp_path))
    account = register_account("Workspace Tenant")
    tenant_id = account["user"]["tenant_id"]
    with TestClient(app) as client:
        workspace_id = _workspace(client, account)
        assert _write(client, account, workspace_id, "a.txt", "a").status_code == 201
        from services.api import database

        db = database.connect(tenant_id)
        try:
            db.execute("UPDATE agent_workspaces SET expires_at=now() - interval '1 hour' WHERE id=?", (workspace_id,))
            db.commit()
        finally:
            db.close()

        collected = client.post("/api/workspaces/gc", headers=_headers(account))
        assert collected.status_code == 200
        assert collected.json()["deleted"] == 1
        assert not Path(tmp_path / tenant_id / workspace_id).exists()
        assert client.get("/api/workspaces", headers=_headers(account)).json() == []


def test_workspace_tools_are_registered_but_granted_explicitly(monkeypatch, tmp_path):
    """工具常驻注册，但写入/发布属于动作，不默认绑给知识助手。"""
    monkeypatch.setenv("IPX_WORKSPACE_ROOT", str(tmp_path))
    names = {"workspace_write", "workspace_read", "workspace_list", "publish_artifact"}
    account = register_account("Workspace Tenant")
    with TestClient(app) as client:
        builtin = client.get("/api/agent/tools", headers=_headers(account))
        assert names <= {tool["name"] for tool in builtin.json()["tools"]}

        assistant = next(agent for agent in client.get("/api/agents", headers=_headers(account)).json()
                         if agent["name"] == "Knowledge Assistant")
        bound = {tool["name"] for tool in
                 client.get(f"/api/agents/{assistant['id']}/tools", headers=_headers(account)).json()}
        assert not names & bound

        tool_id = next(tool["tool_id"] for tool in client.get("/api/tools", headers=_headers(account)).json()
                       if tool["name"] == "workspace_write")
        granted = client.put(f"/api/agents/{assistant['id']}/tools/{tool_id}",
                             json={"enabled": True}, headers=_headers(account))
        assert granted.status_code == 200
        bound = {tool["name"] for tool in
                 client.get(f"/api/agents/{assistant['id']}/tools", headers=_headers(account)).json()}
        assert "workspace_write" in bound


def test_workspace_cross_tenant_isolation(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_WORKSPACE_ROOT", str(tmp_path))
    owner = register_account("Owner Tenant")
    intruder = register_account("Intruder Tenant")
    with TestClient(app) as client:
        workspace_id = _workspace(client, owner)
        assert _write(client, owner, workspace_id, "secret.txt", "classified").status_code == 201
        assert client.get(f"/api/workspaces/{workspace_id}", headers=_headers(intruder)).status_code == 404
        assert client.get(f"/api/workspaces/{workspace_id}/files/content",
                          params={"path": "secret.txt"}, headers=_headers(intruder)).status_code == 404
        assert client.get("/api/workspaces", headers=_headers(intruder)).json() == []

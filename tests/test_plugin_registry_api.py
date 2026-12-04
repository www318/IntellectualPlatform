"""PLG-02：版本化插件注册表 API（真库）。

覆盖：详情、版本列表、清单校验 400、key 不匹配 400、重复版本 409、
摘要一致性、跨租户不可见、非管理员 403。
"""
from __future__ import annotations

import uuid

import pytest

from services.api import database


@pytest.fixture()
def account():
    from conftest import register_account

    return register_account("Plugin Registry Tenant")


def _client(account):
    from fastapi.testclient import TestClient

    from conftest import issue_token
    from services.api.main import app

    token = issue_token(account["user"]["id"], account["user"]["tenant_id"])
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def _register_plugin(db, tenant_id: str, key: str = "acme.demo") -> str:
    plugin_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO plugins(id,tenant_id,key,name,kind,version,description) "
        "VALUES(?,?,?,?, 'product','1.0.0','')",
        (plugin_id, tenant_id, key, key),
    )
    db.commit()
    return plugin_id


def _manifest(key: str = "acme.demo", version: str = "1.0.0") -> dict:
    return {
        "key": key,
        "name": "Demo Plugin",
        "version": version,
        "type": "tool",
        "runtime": "process",
        "entrypoint": ["python", "-m", "main"],
        "capabilities": [{"type": "tool", "id": "acme.demo_lookup"}],
        "permissions": ["tool:read"],
        "config_schema": {"type": "object", "additionalProperties": False},
    }


def test_register_version_and_list(account):
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        plugin_id = _register_plugin(db, tenant_id)
    finally:
        db.close()

    client, headers = _client(account)
    with client:
        created = client.post(
            f"/api/plugins/{plugin_id}/versions",
            headers=headers,
            json={"manifest": _manifest()},
        )
        detail = client.get(f"/api/plugins/{plugin_id}", headers=headers)
        listed = client.get(f"/api/plugins/{plugin_id}/versions", headers=headers)

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["version"] == "1.0.0"
    assert body["status"] == "validated"
    assert len(body["digest"]) == 64
    assert body["manifest"]["key"] == "acme.demo"
    assert detail.status_code == 200
    assert detail.json()["state"] == "registered"
    assert detail.json()["current_version"] is None  # 未安装
    assert listed.status_code == 200 and len(listed.json()) == 1


def test_invalid_manifest_rejected(account):
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        plugin_id = _register_plugin(db, tenant_id)
    finally:
        db.close()

    client, headers = _client(account)
    bad = _manifest()
    bad["version"] = "not-semver"
    bad["entrypoint"] = ["python", "-c", "import os; os.system('x')"]
    with client:
        response = client.post(
            f"/api/plugins/{plugin_id}/versions",
            headers=headers,
            json={"manifest": bad},
        )
    assert response.status_code == 400
    message = response.json()["detail"]
    assert "semver" in message
    assert "shell metacharacters" in message


def test_key_mismatch_rejected(account):
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        plugin_id = _register_plugin(db, tenant_id, key="acme.demo")
    finally:
        db.close()

    client, headers = _client(account)
    with client:
        response = client.post(
            f"/api/plugins/{plugin_id}/versions",
            headers=headers,
            json={"manifest": _manifest(key="acme.other")},
        )
    assert response.status_code == 400
    assert "does not match" in response.json()["detail"]


def test_duplicate_version_conflict(account):
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        plugin_id = _register_plugin(db, tenant_id)
    finally:
        db.close()

    client, headers = _client(account)
    with client:
        first = client.post(
            f"/api/plugins/{plugin_id}/versions",
            headers=headers, json={"manifest": _manifest()},
        )
        second = client.post(
            f"/api/plugins/{plugin_id}/versions",
            headers=headers, json={"manifest": _manifest()},
        )
    assert first.status_code == 201
    assert second.status_code == 409


def test_digest_matches_manifest_digest(account):
    from packages.plugin_spec import PluginPackageManifest

    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        plugin_id = _register_plugin(db, tenant_id)
    finally:
        db.close()

    expected = PluginPackageManifest.from_dict(_manifest()).digest()
    client, headers = _client(account)
    with client:
        created = client.post(
            f"/api/plugins/{plugin_id}/versions",
            headers=headers, json={"manifest": _manifest()},
        )
    assert created.status_code == 201
    assert created.json()["digest"] == expected


def test_non_admin_forbidden(account):
    from conftest import issue_token

    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        plugin_id = _register_plugin(db, tenant_id)
        # is_admin 查 user_roles，不是 token claims——必须建一个真正无 admin 角色的用户。
        peer_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'peer-plugins@example.test','Peer','h')",
            (peer_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()

    client, headers = _client(account)
    peer_headers = {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}
    with client:
        # 读取对同租户用户开放（与列表端点一致），写入必须是管理员。
        read = client.get(f"/api/plugins/{plugin_id}/versions", headers=peer_headers)
        write = client.post(
            f"/api/plugins/{plugin_id}/versions",
            headers=peer_headers, json={"manifest": _manifest()},
        )
    assert read.status_code == 200
    assert write.status_code == 403
    assert headers  # admin token 仍然可用（同套件内后续断言）


def test_cross_tenant_invisible(account):
    from conftest import register_account

    other = register_account("Other Registry Tenant")
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        plugin_id = _register_plugin(db, tenant_id)
    finally:
        db.close()

    client, other_headers = _client(other)
    with client:
        detail = client.get(f"/api/plugins/{plugin_id}", headers=other_headers)
        versions = client.get(
            f"/api/plugins/{plugin_id}/versions", headers=other_headers,
        )
    assert detail.status_code == 404
    assert versions.status_code == 404

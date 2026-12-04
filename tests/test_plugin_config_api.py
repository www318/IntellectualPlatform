"""PLG-04：插件配置 API 与版本化（真库）。

覆盖：写入校验 400、版本递增、回滚、secret 引用落库不落明文、
响应回显脱敏、非管理员 403、跨租户 404。
"""
from __future__ import annotations

import json
import uuid

import pytest

from services.api import database
from services.plugin_platform import config as plugin_config
from services.plugin_platform import registry

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "base_url": {"type": "string"},
        "timeout": {"type": "integer", "minimum": 1, "maximum": 300},
        "credentials": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"token": {"type": "object"}},
        },
    },
    "required": ["base_url"],
}


@pytest.fixture()
def account():
    from conftest import register_account

    return register_account("Plugin Config API Tenant")


def _client(account):
    from fastapi.testclient import TestClient

    from conftest import issue_token
    from services.api.main import app

    token = issue_token(account["user"]["id"], account["user"]["tenant_id"])
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def _plugin_with_version(tenant_id: str) -> str:
    from packages.plugin_spec import PluginPackageManifest

    db = database.connect(tenant_id)
    try:
        plugin_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO plugins(id,tenant_id,key,name,kind,version) "
            "VALUES(?,?, 'acme.cfg', 'Cfg', 'product', '1.0.0')",
            (plugin_id, tenant_id),
        )
        manifest = PluginPackageManifest.from_dict({
            "key": "acme.cfg",
            "name": "Cfg",
            "version": "1.0.0",
            "type": "tool",
            "runtime": "process",
            "entrypoint": ["python", "main.py"],
            "config_schema": SCHEMA,
        })
        registry.register_version(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            manifest=manifest, digest=manifest.digest(),
        )
        db.commit()
        return plugin_id
    finally:
        db.close()


def test_put_get_config_and_versions(account):
    tenant_id = account["user"]["tenant_id"]
    plugin_id = _plugin_with_version(tenant_id)
    client, headers = _client(account)

    with client:
        invalid = client.put(
            f"/api/plugins/{plugin_id}/config",
            headers=headers, json={"values": {"timeout": 9999}},
        )
        created = client.put(
            f"/api/plugins/{plugin_id}/config",
            headers=headers,
            json={"values": {
                "base_url": "https://api.example.test",
                "timeout": 30,
                "credentials": {"token": {"$secret": "ACME_TOKEN"}},
            }},
        )
        fetched = client.get(f"/api/plugins/{plugin_id}/config", headers=headers)
        versions = client.get(
            f"/api/plugins/{plugin_id}/config/versions", headers=headers,
        )

    assert invalid.status_code == 400
    assert "base_url" in invalid.json()["detail"]

    assert created.status_code == 200, created.text
    assert created.json()["config_version"] == 1
    assert created.json()["schema"] == SCHEMA

    body = fetched.json()
    assert body["config_version"] == 1
    # 回显脱敏：只有引用 + $set，绝无明文。
    token_ref = body["values"]["credentials"]["token"]
    assert token_ref["$secret"] == "ACME_TOKEN"
    assert set(token_ref) <= {"$secret", "$set"}
    assert "value" not in token_ref

    assert versions.status_code == 200
    assert len(versions.json()) == 1


def test_secret_reference_stored_not_plaintext(account):
    tenant_id = account["user"]["tenant_id"]
    plugin_id = _plugin_with_version(tenant_id)
    client, headers = _client(account)

    with client:
        client.put(
            f"/api/plugins/{plugin_id}/config",
            headers=headers,
            json={"values": {
                "base_url": "https://api.example.test",
                "credentials": {"token": {"$secret": "ACME_TOKEN"}},
            }},
        )

    db = database.connect(tenant_id)
    try:
        row = db.execute(
            "SELECT values_json FROM plugin_config_versions "
            "WHERE tenant_id=? AND plugin_id=?",
            (tenant_id, plugin_id),
        ).fetchone()
    finally:
        db.close()
    stored = row["values_json"]
    if isinstance(stored, str):
        stored = json.loads(stored)
    assert stored["credentials"]["token"] == {"$secret": "ACME_TOKEN"}
    # 库里绝无明文形态。
    assert "plaintext" not in json.dumps(stored)


def test_config_version_rollback(account):
    tenant_id = account["user"]["tenant_id"]
    plugin_id = _plugin_with_version(tenant_id)
    client, headers = _client(account)

    with client:
        client.put(
            f"/api/plugins/{plugin_id}/config", headers=headers,
            json={"values": {"base_url": "https://one.example.test"}},
        )
        client.put(
            f"/api/plugins/{plugin_id}/config", headers=headers,
            json={"values": {"base_url": "https://two.example.test"}},
        )
        rollback = client.post(
            f"/api/plugins/{plugin_id}/config/versions/1/activate",
            headers=headers,
        )
        active = client.get(f"/api/plugins/{plugin_id}/config", headers=headers)
        missing = client.post(
            f"/api/plugins/{plugin_id}/config/versions/99/activate",
            headers=headers,
        )

    assert rollback.status_code == 200
    assert active.json()["config_version"] == 1
    assert active.json()["values"]["base_url"] == "https://one.example.test"
    assert missing.status_code == 400


def test_config_requires_admin(account):
    from conftest import issue_token

    tenant_id = account["user"]["tenant_id"]
    plugin_id = _plugin_with_version(tenant_id)
    peer_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'peer-cfg@example.test','Peer','h')",
            (peer_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()

    client, _ = _client(account)
    peer_headers = {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}
    with client:
        read = client.get(f"/api/plugins/{plugin_id}/config", headers=peer_headers)
        write = client.put(
            f"/api/plugins/{plugin_id}/config",
            headers=peer_headers, json={"values": {"base_url": "https://x.test"}},
        )
    assert read.status_code == 200
    assert write.status_code == 403


def test_cross_tenant_config_404(account):
    from conftest import register_account

    other = register_account("Other Config Tenant")
    plugin_id = _plugin_with_version(account["user"]["tenant_id"])
    client, other_headers = _client(other)
    with client:
        read = client.get(
            f"/api/plugins/{plugin_id}/config", headers=other_headers,
        )
        write = client.put(
            f"/api/plugins/{plugin_id}/config",
            headers=other_headers, json={"values": {"base_url": "https://x.test"}},
        )
    assert read.status_code == 404
    assert write.status_code == 404


def test_activate_config_versioning_direct():
    """真库：版本递增、激活指针、回滚、非法值不产生新版本。"""
    from conftest import register_account

    account = register_account("Plugin Config Direct Tenant")
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        plugin_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO plugins(id,tenant_id,key,name,kind,version) "
            "VALUES(?,?, 'acme.direct', 'Cfg', 'product', '1.0.0')",
            (plugin_id, tenant_id),
        )
        db.commit()

        first = plugin_config.activate_config(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            values={"base_url": "https://one.example.test"}, schema=SCHEMA,
        )
        second = plugin_config.activate_config(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            values={"base_url": "https://two.example.test"}, schema=SCHEMA,
        )
        assert (first, second) == (1, 2)

        active = plugin_config.active_config(db, tenant_id, plugin_id)
        assert active[0] == 2

        plugin_config.activate_version(
            db, tenant_id=tenant_id, plugin_id=plugin_id, config_version=1,
        )
        active = plugin_config.active_config(db, tenant_id, plugin_id)
        assert active[0] == 1
        assert active[1]["base_url"] == "https://one.example.test"
        assert len(plugin_config.list_versions(db, tenant_id, plugin_id)) == 2

        with pytest.raises(plugin_config.ConfigError):
            plugin_config.activate_config(
                db, tenant_id=tenant_id, plugin_id=plugin_id,
                values={"timeout": -1}, schema=SCHEMA,
            )
        assert len(plugin_config.list_versions(db, tenant_id, plugin_id)) == 2
    finally:
        db.close()

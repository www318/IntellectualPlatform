"""PLG-08：插件平台安全加固（真库 + 单元）。

覆盖：跨租户读/装/派发全拒、secret 明文不落库不回显、非管理员 403 记
security.admin_access_denied、egress 白名单外拒绝、digest 不符安装失败且
不留版本、缺 tool:execute 派发 fail-closed 并落 plugin_tool_denied、
entrypoint / 数据目录逃逸兜底。
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path

import pytest

from packages.plugin_spec import PluginPackageManifest
from services.api import database
from services.plugin_platform import config as plugin_config
from services.plugin_platform import gateway, lifecycle, registry, security
from services.plugin_platform.installer import InstallContext, InstallerError, install
from services.plugin_platform.supervisor import PluginSupervisor

FIXTURE = Path(__file__).with_name("plugin_fixture_app.py")

MANIFEST = {
    "key": "acme.sec",
    "name": "Security Demo",
    "version": "1.0.0",
    "type": "tool",
    "runtime": "process",
    "entrypoint": [sys.executable, str(FIXTURE)],
    "capabilities": [
        {"type": "tool", "id": "acme.sec.echo", "side_effects": False},
    ],
    "permissions": ["tool:read", "tool:execute"],
    "config_schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "endpoint": {"type": "string"},
            "token": {"type": "object"},
        },
    },
}


@pytest.fixture()
def account():
    from conftest import register_account

    return register_account("Plugin Security Tenant")


@pytest.fixture()
def tenant(account):
    return account["user"]["tenant_id"]


def _client(account):
    from fastapi.testclient import TestClient

    from conftest import issue_token
    from services.api.main import app

    token = issue_token(account["user"]["id"], account["user"]["tenant_id"])
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def _ready_plugin(tenant_id: str, *, permissions: list[str] | None = None,
                  key: str = "acme.sec") -> str:
    """登记 + 安装一个插件版本（不启动进程）。"""
    db = database.connect(tenant_id)
    try:
        plugin_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO plugins(id,tenant_id,key,name,kind,version,enabled) "
            "VALUES(?,?,?, 'Sec', 'product', '1.0.0', true)",
            (plugin_id, tenant_id, key),
        )
        payload = dict(MANIFEST)
        payload["key"] = key
        if permissions is not None:
            payload["permissions"] = permissions
        spec = PluginPackageManifest.from_dict(payload)
        registry.register_version(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            manifest=spec, digest=spec.digest(),
        )
        registry.mark_status(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            version="1.0.0", status="installed",
        )
        lifecycle.transition(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            to=lifecycle.PluginState.VALIDATING,
        )
        lifecycle.transition(
            db, tenant_id=tenant_id, plugin_id=plugin_id,
            to=lifecycle.PluginState.INSTALLED,
        )
        db.commit()
        return plugin_id
    finally:
        db.close()


def _security_events(tenant_id: str, event: str) -> list[dict]:
    db = database.connect(tenant_id)
    try:
        rows = db.execute(
            "SELECT details FROM audit_logs "
            "WHERE tenant_id=? AND action=?",
            (tenant_id, f"security.{event}"),
        ).fetchall()
    finally:
        db.close()
    out = []
    for row in rows:
        details = row["details"]
        if isinstance(details, str):
            details = json.loads(details)
        out.append(details)
    return out


# ---------------------------------------------------------------------------
# 跨租户隔离
# ---------------------------------------------------------------------------

def test_cross_tenant_read_and_install_denied(account):
    from conftest import register_account

    tenant_id = account["user"]["tenant_id"]
    plugin_id = _ready_plugin(tenant_id)
    other = register_account("Plugin Security Other Tenant")
    client, headers = _client(other)

    with client:
        detail = client.get(f"/api/plugins/{plugin_id}", headers=headers)
        versions = client.get(
            f"/api/plugins/{plugin_id}/versions", headers=headers,
        )
        installed = client.post(
            f"/api/plugins/{plugin_id}/install", headers=headers,
        )
        config_read = client.get(
            f"/api/plugins/{plugin_id}/config", headers=headers,
        )

    assert detail.status_code == 404
    assert versions.status_code == 404
    assert installed.status_code == 404
    assert config_read.status_code == 404


def test_cross_tenant_dispatch_denied(tenant):
    from conftest import register_account

    plugin_id = _ready_plugin(tenant)
    db = database.connect(tenant)
    try:
        gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
    finally:
        db.close()

    other = register_account("Plugin Security Dispatch Tenant")[
        "user"]["tenant_id"]
    g = gateway.PluginCapabilityGateway(
        PluginSupervisor(data_dir=Path("/tmp/ipx-sec-cross")),
    )
    with pytest.raises(gateway.GatewayError) as excinfo:
        asyncio.run(g.dispatch(
            tenant_id=other, tool="acme.sec.echo", arguments={},
        ))
    assert excinfo.value.code == "tool_not_found"


# ---------------------------------------------------------------------------
# 策略判定（fail-closed）
# ---------------------------------------------------------------------------

def test_dispatch_without_tool_execute_denied(tenant):
    """清单未声明 tool:execute → 派发拒绝 + 落 plugin_tool_denied 事件。"""
    plugin_id = _ready_plugin(tenant, permissions=["tool:read"])
    db = database.connect(tenant)
    try:
        gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
    finally:
        db.close()

    g = gateway.PluginCapabilityGateway(
        PluginSupervisor(data_dir=Path("/tmp/ipx-sec-deny")),
    )
    with pytest.raises(security.SecurityError) as excinfo:
        asyncio.run(g.dispatch(
            tenant_id=tenant, tool="acme.sec.echo", arguments={},
        ))
    assert excinfo.value.event == "plugin_tool_denied"

    events = _security_events(tenant, "plugin_tool_denied")
    assert events, "拒绝必须落安全事件"
    assert events[-1]["plugin_key"] == "acme.sec"
    assert events[-1]["outcome"] == "denied"
    assert "user_permission" in events[-1]["reasons"]


def test_dispatch_with_tool_execute_allowed(tenant):
    """声明了 tool:execute 的插件通过策略层（在实例检查处失败而非策略层）。"""
    plugin_id = _ready_plugin(tenant)
    db = database.connect(tenant)
    try:
        gateway.sync_plugin_tools(db, tenant_id=tenant, plugin_id=plugin_id)
    finally:
        db.close()

    g = gateway.PluginCapabilityGateway(
        PluginSupervisor(data_dir=Path("/tmp/ipx-sec-allow")),
    )
    # 插件未启动：应越过策略层，在 not_running 处失败——证明权限判定放行。
    with pytest.raises(gateway.GatewayError) as excinfo:
        asyncio.run(g.dispatch(
            tenant_id=tenant, tool="acme.sec.echo", arguments={},
        ))
    assert excinfo.value.code == "not_running"
    assert _security_events(tenant, "plugin_tool_denied") == []


def test_non_admin_403_recorded(account):
    from conftest import issue_token

    tenant_id = account["user"]["tenant_id"]
    peer_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'peer-sec@example.test','Peer','h')",
            (peer_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()

    client, _ = _client(account)
    peer_headers = {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}
    with client:
        response = client.post(
            "/api/plugins", headers=peer_headers,
            json={"key": "acme.x", "name": "X", "version": "1.0.0",
                  "kind": "product"},
        )
    assert response.status_code == 403

    events = _security_events(tenant_id, "admin_access_denied")
    assert events, "非管理员访问管理面必须落安全事件"
    assert events[-1]["outcome"] == "denied"


# ---------------------------------------------------------------------------
# secret：明文不落库、不回显
# ---------------------------------------------------------------------------

def test_secret_plaintext_never_stored_or_echoed(account, monkeypatch):
    monkeypatch.setenv("SECURE_TOKEN_123", "super-secret-value")
    tenant_id = account["user"]["tenant_id"]
    plugin_id = _ready_plugin(tenant_id)
    client, headers = _client(account)

    with client:
        created = client.put(
            f"/api/plugins/{plugin_id}/config", headers=headers,
            json={"values": {
                "endpoint": "https://api.example.test",
                "token": {"$secret": "SECURE_TOKEN_123"},
            }},
        )
        fetched = client.get(
            f"/api/plugins/{plugin_id}/config", headers=headers,
        )
    assert created.status_code == 200, created.text

    # 回显绝无明文。
    assert "super-secret-value" not in fetched.text
    token_ref = fetched.json()["values"]["token"]
    assert set(token_ref) <= {"$secret", "$set"}

    # 库里只存引用。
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
    assert stored["token"] == {"$secret": "SECURE_TOKEN_123"}
    assert "super-secret-value" not in json.dumps(stored)

    # 运行时才展开明文；回显路径永远走 redact。
    resolved = plugin_config.resolve_values(stored)
    assert resolved["token"] == "super-secret-value"
    redacted = plugin_config.redact(stored)
    assert redacted["token"] == {"$secret": "SECURE_TOKEN_123", "$set": True}


# ---------------------------------------------------------------------------
# egress 白名单
# ---------------------------------------------------------------------------

def _network_manifest(network: str, hosts: list[str] | None = None) -> PluginPackageManifest:
    payload = dict(MANIFEST)
    payload["network"] = network
    if hosts is not None:
        payload["allowed_hosts"] = hosts
    return PluginPackageManifest.from_dict(payload)


def test_egress_network_none_rejects_all():
    manifest = _network_manifest("none")
    with pytest.raises(security.SecurityError) as excinfo:
        security.assert_egress_allowed("api.example.test", manifest)
    assert excinfo.value.event == "plugin_egress_denied"
    assert not excinfo.value.retryable


def test_egress_allowlist_enforced():
    manifest = _network_manifest(
        "egress_allowlist", ["api.example.test", "*.vendor.test"],
    )
    security.assert_egress_allowed("api.example.test", manifest)
    security.assert_egress_allowed("api.vendor.test", manifest)
    security.assert_egress_allowed("vendor.test", manifest)

    with pytest.raises(security.SecurityError):
        security.assert_egress_allowed("evil.example.test", manifest)
    with pytest.raises(security.SecurityError):
        security.assert_egress_allowed("api.vendor.test.evil.test", manifest)
    with pytest.raises(security.SecurityError):
        security.assert_egress_allowed("not-a-host", manifest)


# ---------------------------------------------------------------------------
# 制品完整性 / 路径 / argv 兜底
# ---------------------------------------------------------------------------

def test_artifact_digest_mismatch_rejected(tmp_path):
    artifact = tmp_path / "plugin.zip"
    artifact.write_bytes(b"tampered-bytes")
    with pytest.raises(security.SecurityError) as excinfo:
        security.verify_artifact("0" * 64, artifact)
    assert excinfo.value.event == "plugin_artifact_digest_mismatch"
    assert excinfo.value.retryable is False

    # 正确摘要通过。
    security.verify_artifact(security.sha256_file(artifact), artifact)

    # 声明签名就必须给出结构完整的签名。
    with pytest.raises(security.SecurityError) as excinfo:
        security.verify_artifact(
            security.sha256_file(artifact), artifact,
            signature={"key_id": "k1", "value": "zz"},
        )
    assert excinfo.value.event == "plugin_artifact_signature_invalid"


def test_install_digest_mismatch_leaves_no_installed_version(tenant, tmp_path):
    db = database.connect(tenant)
    try:
        plugin_id = _ready_plugin(tenant)
        version = registry.current_version(db, tenant, plugin_id)
        status_before = version["status"]
        context = InstallContext(tenant_id=tenant, data_dir=tmp_path / "data")
        context.data_dir.mkdir(parents=True, exist_ok=True)
        archive = context.data_dir / "plugin.zip"
        archive.write_bytes(b"not-the-registered-artifact")

        from services.plugin_platform import jobs as job_queue

        job, _ = job_queue.enqueue_job(
            db, tenant_id=tenant, plugin_id=plugin_id,
            version_id=version["id"], action="install",
            idempotency_key=f"sec:{uuid.uuid4().hex}",
        )
        db.commit()
        with pytest.raises(InstallerError) as excinfo:
            install(
                db, context, job,
                artifact_ref="plugin.zip", expected_digest="0" * 64,
            )
        assert excinfo.value.retryable is False
        # 摘要不符：确定性失败，不留插件目录，版本状态不因失败而推进。
        assert not (context.data_dir / "acme.sec" / "1.0.0").exists()
        after = registry.get_version(db, tenant, version["id"])
        assert after["status"] == status_before
    finally:
        db.close()


def test_entrypoint_shell_injection_rejected():
    with pytest.raises(security.SecurityError) as excinfo:
        security.assert_entrypoint_safe(["python", "-c", "import os; os.system('x')"])
    assert excinfo.value.event == "plugin_entrypoint_shell_injection"
    with pytest.raises(security.SecurityError):
        security.assert_entrypoint_safe("python main.py")
    with pytest.raises(security.SecurityError):
        security.assert_entrypoint_safe([])
    security.assert_entrypoint_safe(["python", "main.py"])


def test_path_escape_rejected(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    inside = root / "plugin" / "main.py"
    inside.parent.mkdir(parents=True, exist_ok=True)
    inside.write_text("ok", encoding="utf-8")
    assert security.assert_safe_path(inside, root=root) == inside.resolve()

    with pytest.raises(security.SecurityError) as excinfo:
        security.assert_safe_path(tmp_path / "outside.txt", root=root)
    assert excinfo.value.event == "plugin_path_escape"

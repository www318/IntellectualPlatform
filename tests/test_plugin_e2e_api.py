"""PLG-13：插件平台端到端（真库 + 真子进程 + 示例插件包）。

单条主链路覆盖验收计划的全部阶段：

    非法 manifest 400 → 注册 → 版本+digest → 安装 job 202 轮询 succeeded
    （ProcessRuntime 真起 acme-cost-guard）→ 配置（secret 缺失报错、回显脱敏）
    → 工具同步 → Gateway 派发落 tool_executions+span → deny hook 阻断
    → 市场提交/审核/发布 → 停止/启动/重启 → 卸载清理
    → 非管理员 403 / 跨租户 404
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from packages.plugin_spec import PluginPackageManifest
from services.api import database
from services.api.main import app
from services.plugin_platform import gateway, supervisor as supervisor_mod, worker

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_DIR = REPO_ROOT / "examples" / "plugins" / "python" / "acme-cost-guard"
PLUGIN_KEY = "acme.cost-guard"
ARTIFACT = "acme.cost-guard-1.0.0.zip"


@pytest.fixture()
def account():
    return register_account("Plugin E2E Tenant")


@pytest.fixture()
def tenant(account):
    return account["user"]["tenant_id"]


@pytest.fixture()
def headers(account):
    token = issue_token(account["user"]["id"], account["user"]["tenant_id"])
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def e2e_env(tmp_path, monkeypatch):
    """独立数据目录 + 单例重置 + SDK 可被插件子进程 import。"""
    data_dir = tmp_path / "plugin-data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("IPX_PLUGIN_DATA_DIR", str(data_dir))
    monkeypatch.setenv("PYTHONPATH", str(REPO_ROOT))
    # 单例与 worker 缓存都要跟着新数据目录走。
    import services.plugin_platform.supervisor as sup_mod

    monkeypatch.setattr(sup_mod, "_default", None)
    monkeypatch.setattr(worker, "_supervisor_instance", None)
    return data_dir


def _run_pending_job(tenant_id: str, *, expect: str = "succeeded") -> None:
    """把队列里的下一个 job 跑掉（等价于 worker 的一次抽任务）。"""
    deadline = time.time() + 60
    while time.time() < deadline:
        outcome = worker.process_one(tenant_id)
        if outcome:
            assert outcome == expect, f"job outcome={outcome} (expect {expect})"
            return
        time.sleep(0.05)
    raise AssertionError("没有可处理的插件任务")


def _make_artifact(data_dir: Path) -> Path:
    """把示例插件打成 zip（条目在归档根部，解压即入口所在目录）。"""
    archive_path = data_dir / ARTIFACT
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(EXAMPLE_DIR.iterdir()):
            if item.is_file():
                archive.write(item, arcname=item.name)
    return archive_path


def _peer_headers(tenant_id: str) -> dict:
    peer_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,'e2e-peer@example.test','Peer','h')",
            (peer_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()
    return {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}


def test_plugin_e2e_full_flow(client, account, tenant, headers, e2e_env):
    data_dir: Path = e2e_env
    manifest_json = json.loads(
        (EXAMPLE_DIR / "ipx-plugin.json").read_text(encoding="utf-8"),
    )

    # ------------------------------------------------------------------
    # 1. 非法 manifest 400（注册前先有插件壳）
    # ------------------------------------------------------------------
    created = client.post("/api/plugins", headers=headers, json={
        "key": PLUGIN_KEY,
        "name": "Acme Cost Guard",
        "version": "1.0.0",
        "kind": "product",
        "description": manifest_json["description"],
        "permissions": manifest_json["permissions"],
        "hooks": manifest_json["hooks"],
    })
    assert created.status_code == 201, created.text
    plugin_id = created.json()["id"]
    assert created.json()["state"] == "registered"

    bad_manifest = dict(manifest_json, key="Bad Key!", version="1.0.0")
    bad = client.post(
        f"/api/plugins/{plugin_id}/versions", headers=headers,
        json={"manifest": bad_manifest},
    )
    assert bad.status_code == 400, bad.text

    # ------------------------------------------------------------------
    # 2. 版本登记 + digest（指向示例包制品）
    # ------------------------------------------------------------------
    _make_artifact(data_dir)
    version = client.post(
        f"/api/plugins/{plugin_id}/versions", headers=headers,
        json={"manifest": manifest_json, "source": "upload",
              "artifact_ref": ARTIFACT},
    )
    assert version.status_code == 201, version.text
    version_body = version.json()
    expected_digest = PluginPackageManifest.from_dict(manifest_json).digest()
    assert version_body["digest"] == expected_digest
    version_id = version_body["id"]

    # ------------------------------------------------------------------
    # 3. 安装 job：202 → worker 处理 → succeeded（ProcessRuntime 真起插件）
    # ------------------------------------------------------------------
    accepted = client.post(
        f"/api/plugins/{plugin_id}/install", headers=headers,
        params={"idempotency_key": "e2e-install-1"},
    )
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["job_id"]
    queued = client.get(f"/api/plugins/jobs/{job_id}", headers=headers)
    assert queued.status_code == 200
    assert queued.json()["status"] in ("queued", "running")

    _run_pending_job(tenant)

    job = client.get(f"/api/plugins/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "succeeded", job

    detail = client.get(f"/api/plugins/{plugin_id}", headers=headers).json()
    assert detail["current_version"]["status"] == "installed"
    assert detail["state"] in ("installed", "starting", "running")
    assert detail["runtime_kind"] == "process"
    # 包已解压到数据目录。
    package_dir = data_dir / PLUGIN_KEY / "1.0.0"
    assert (package_dir / "main.py").exists()
    assert (package_dir / "ipx-plugin.json").exists()

    # 安装挂接已把 runtime 拉起（ready 握手完成）。
    runtime = client.get(f"/api/plugins/{plugin_id}/runtime", headers=headers).json()
    assert runtime["instance"] is not None
    assert runtime["instance"]["state"] == "ready"
    assert runtime["instance"]["pid"]

    # ------------------------------------------------------------------
    # 4. 配置：secret 缺失报错、回显脱敏
    # ------------------------------------------------------------------
    configured = client.put(
        f"/api/plugins/{plugin_id}/config", headers=headers,
        json={"values": {
            "budget": 1.0,
            "currency": "USD",
            "api_token": {"$secret": "E2E_COST_TOKEN"},
        }},
    )
    assert configured.status_code == 200, configured.text
    body = configured.json()
    # 缺失要在读取时报出来（环境里没有 E2E_COST_TOKEN）。
    assert body["missing_secrets"] == ["E2E_COST_TOKEN"]
    assert body["values"]["api_token"] == {
        "$secret": "E2E_COST_TOKEN", "$set": False,
    }

    fetched = client.get(f"/api/plugins/{plugin_id}/config", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["missing_secrets"] == ["E2E_COST_TOKEN"]

    # 库里只存引用（明文永不见库）。
    db = database.connect(tenant)
    try:
        stored = db.execute(
            "SELECT values_json FROM plugin_config_versions "
            "WHERE tenant_id=? AND plugin_id=? ORDER BY config_version DESC "
            "LIMIT 1",
            (tenant, plugin_id),
        ).fetchone()
    finally:
        db.close()
    values = stored["values_json"]
    if isinstance(values, str):
        values = json.loads(values)
    assert values["api_token"] == {"$secret": "E2E_COST_TOKEN"}

    # secret 引用形状非法 → 400 报错。
    malformed = client.put(
        f"/api/plugins/{plugin_id}/config", headers=headers,
        json={"values": {"api_token": {"$secret": "not-a-valid-name"}}},
    )
    assert malformed.status_code == 400

    # ------------------------------------------------------------------
    # 5. 工具同步（3 个能力进 tool 目录）
    # ------------------------------------------------------------------
    synced = client.post(f"/api/plugins/{plugin_id}/tools/sync", headers=headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["count"] == 3
    assert "acme.cost-guard.estimate" in synced.json()["tools"]

    # ------------------------------------------------------------------
    # 6. 重启一次让运行中的实例吃到新配置（config 文件在 start 时写入）
    # ------------------------------------------------------------------
    restarted = client.post(
        f"/api/plugins/{plugin_id}/runtime/restart", headers=headers,
        params={"idempotency_key": "e2e-restart-1"},
    )
    assert restarted.status_code == 202, restarted.text
    _run_pending_job(tenant)
    runtime = client.get(f"/api/plugins/{plugin_id}/runtime", headers=headers).json()
    assert runtime["instance"]["state"] == "ready"

    # ------------------------------------------------------------------
    # 7. Gateway 派发：落 tool_executions + span + 用量
    # ------------------------------------------------------------------
    gw = gateway.PluginCapabilityGateway(supervisor_mod.get_supervisor())
    result = asyncio.run(gw.dispatch(
        tenant_id=tenant, tool="acme.cost-guard.estimate",
        arguments={"model": "acme-mini", "prompt_tokens": 1_000_000,
                   "completion_tokens": 0},
        actor="e2e",
    ))
    assert result["estimated_cost_usd"] == 0.15
    assert result["currency"] == "USD"

    db = database.connect(tenant)
    try:
        execution = db.execute(
            "SELECT status, tool_name FROM tool_executions "
            "WHERE tenant_id=? AND plugin_id=?",
            (tenant, plugin_id),
        ).fetchone()
        assert execution is not None
        assert execution["status"] == "succeeded"
        span = db.execute(
            "SELECT status FROM spans WHERE tenant_id=? AND name=? "
            "ORDER BY started_at DESC LIMIT 1",
            (tenant, f"plugin.{PLUGIN_KEY}.acme.cost-guard.estimate"),
        ).fetchone()
        assert span is not None and span["status"] == "succeeded"
    finally:
        db.close()

    usage = client.get(
        f"/api/plugins/{plugin_id}/usage", headers=headers,
    ).json()
    assert usage["calls"] == 1
    assert usage["errors"] == 0
    assert usage["by_tool"][0]["tool"] == "acme.cost-guard.estimate"
    assert usage["recent_traces"][0]["status"] == "succeeded"

    # ------------------------------------------------------------------
    # 8. deny hook 阻断（预算 1.0）+ 安全审计
    # ------------------------------------------------------------------
    denied = asyncio.run(gw.invoke_hook(
        tenant_id=tenant, plugin_id=plugin_id, event="tool.pre_invoke",
        payload={"tool": "acme.cost-guard.estimate", "estimated_cost": 5.0},
    ))
    assert denied["effect"] == "deny"
    assert "budget" in denied["message"]

    allowed = asyncio.run(gw.invoke_hook(
        tenant_id=tenant, plugin_id=plugin_id, event="tool.pre_invoke",
        payload={"tool": "acme.cost-guard.estimate", "estimated_cost": 0.5},
    ))
    assert allowed["effect"] == "allow"

    db = database.connect(tenant)
    try:
        audits = db.execute(
            "SELECT action FROM audit_logs WHERE tenant_id=? "
            "AND action LIKE 'plugin.%'",
            (tenant,),
        ).fetchall()
        actions = {row["action"] for row in audits}
        assert "plugin.install.requested" in actions
        assert "plugin.config.update" in actions
        assert "plugin.tools.sync" in actions
    finally:
        db.close()

    # ------------------------------------------------------------------
    # 9. 市场：提交 → 审核 → 发布 → 目录可见
    # ------------------------------------------------------------------
    submission = client.post(
        "/api/plugin-marketplace/submissions", headers=headers,
        json={"plugin_id": plugin_id, "version_id": version_id,
              "note": "e2e release"},
    )
    assert submission.status_code == 201, submission.text
    submission_id = submission.json()["id"]

    decided = client.post(
        f"/api/plugin-marketplace/submissions/{submission_id}/decision",
        headers=headers, json={"decision": "approved", "note": "lgtm"},
    )
    assert decided.status_code == 200, decided.text

    published = client.post(
        f"/api/plugin-marketplace/submissions/{submission_id}/publish",
        headers=headers, params={"visibility": "public"},
    )
    assert published.status_code == 200, published.text

    listings = client.get(
        "/api/plugin-marketplace/listings", headers=headers,
    ).json()
    assert [item["title"] for item in listings] == ["Acme Cost Guard"]
    assert listings[0]["published"] is True

    # ------------------------------------------------------------------
    # 10. 停止 / 启动
    # ------------------------------------------------------------------
    stopped = client.post(
        f"/api/plugins/{plugin_id}/runtime/stop", headers=headers,
    )
    assert stopped.status_code == 202, stopped.text
    _run_pending_job(tenant)
    runtime = client.get(f"/api/plugins/{plugin_id}/runtime", headers=headers).json()
    assert runtime["instance"]["state"] == "stopped"

    started = client.post(f"/api/plugins/{plugin_id}/runtime/start", headers=headers)
    assert started.status_code == 202, started.text
    _run_pending_job(tenant)
    runtime = client.get(f"/api/plugins/{plugin_id}/runtime", headers=headers).json()
    assert runtime["instance"]["state"] == "ready"

    # ------------------------------------------------------------------
    # 11. 卸载清理：版本 revoked、目录删除、实例停止
    # ------------------------------------------------------------------
    uninstalled = client.post(f"/api/plugins/{plugin_id}/uninstall", headers=headers)
    assert uninstalled.status_code == 202, uninstalled.text
    _run_pending_job(tenant)

    versions = client.get(
        f"/api/plugins/{plugin_id}/versions", headers=headers,
    ).json()
    by_id = {item["id"]: item for item in versions}
    assert by_id[version_id]["status"] == "revoked"
    assert not package_dir.exists(), "卸载必须清理插件目录"

    detail = client.get(f"/api/plugins/{plugin_id}", headers=headers).json()
    assert detail["state"] == "uninstalled"
    runtime = client.get(f"/api/plugins/{plugin_id}/runtime", headers=headers).json()
    assert runtime["instance"]["state"] == "stopped"

    # ------------------------------------------------------------------
    # 12. 非管理员 403 / 跨租户 404
    # ------------------------------------------------------------------
    peer = _peer_headers(tenant)
    assert client.post(
        "/api/plugins", headers=peer,
        json={"key": "acme.x", "name": "X", "version": "1.0.0",
              "kind": "product"},
    ).status_code == 403
    assert client.post(
        f"/api/plugins/{plugin_id}/install", headers=peer,
    ).status_code == 403
    assert client.put(
        f"/api/plugins/{plugin_id}/config", headers=peer,
        json={"values": {}},
    ).status_code == 403
    assert client.post(
        "/api/plugin-marketplace/submissions", headers=peer,
        json={"plugin_id": plugin_id},
    ).status_code == 403

    other = register_account("Plugin E2E Other Tenant")
    other_headers = {
        "Authorization": f"Bearer {issue_token(other['user']['id'], other['user']['tenant_id'])}",
    }
    assert client.get(
        f"/api/plugins/{plugin_id}", headers=other_headers,
    ).status_code == 404
    assert client.get(
        f"/api/plugins/{plugin_id}/usage", headers=other_headers,
    ).status_code == 404
    assert client.post(
        f"/api/plugins/{plugin_id}/install", headers=other_headers,
    ).status_code == 404
    other_listings = client.get(
        "/api/plugin-marketplace/listings", headers=other_headers,
    )
    # public 目录是唯一被授权的跨租户读：其他租户能看到这条。
    assert other_listings.status_code == 200
    assert [item["title"] for item in other_listings.json()] == [
        "Acme Cost Guard",
    ]
    assert client.get(
        f"/api/plugin-marketplace/submissions/{submission_id}",
        headers=other_headers,
    ).status_code == 404

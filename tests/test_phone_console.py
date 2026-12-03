"""手机控制台：管理员可见性、定向下发与审计。

跑在真实数据库上，网关调用本身被替换成内存响应；这样既能证明权限与查询是按租户
隔离的，也不会让用例依赖 docker 里的 device-gateway。
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from conftest import register_account
from services.agent_runtime import device_tools
from services.api.main import app
from services.api.routers import phone as phone_router


@pytest.fixture(autouse=True)
def _channel_secret(monkeypatch):
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "phone-console-test-secret-32-bytes-long")


@pytest.fixture(autouse=True)
def _offline_gateway(monkeypatch):
    monkeypatch.setattr(phone_router, "online_device_ids", lambda tenant_id, timeout=2.0: set())
    yield


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _register_device(client: TestClient, account: dict,
                     capabilities=("local_read_file",)) -> dict:
    response = client.post(
        "/api/devices",
        headers=_headers(account),
        json={
            "name": "Phone test Mac", "platform": "darwin",
            "workspace": "/Users/me/project", "capabilities": list(capabilities),
        },
    )
    assert response.status_code == 201, response.text
    device = response.json()
    # 注册只产生待批准的配对请求；手机端只列 active 设备，这里直接批准。
    approved = client.post(f"/api/devices/{device['id']}/approve", headers=_headers(account))
    assert approved.status_code == 200, approved.text
    return {**device, **approved.json()}


def _audits(tenant_id: str, device_id: str):
    from services.api import database

    db = database.connect(tenant_id)
    try:
        rows = db.execute(
            "SELECT action,details FROM audit_logs "
            "WHERE tenant_id=? AND resource_id=? AND action='phone.device.invoke' "
            "ORDER BY created_at DESC",
            (tenant_id, device_id),
        ).fetchall()
        # 连接层把 jsonb 当文本取回来，与设备审计的 _arguments 处理一致。
        return [
            {"action": row["action"],
             "details": json.loads(row["details"]) if isinstance(row["details"], str)
             else row["details"]}
            for row in rows
        ]
    finally:
        db.close()


def test_phone_devices_requires_a_tenant_admin():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    from services.api import database

    db = database.connect(tenant_id)
    try:
        db.execute("DELETE FROM user_roles WHERE tenant_id=? AND user_id=?",
                   (tenant_id, account["user"]["id"]))
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        assert client.get("/api/phone/devices", headers=_headers(account)).status_code == 403


def test_phone_devices_lists_only_the_callers_tenant(monkeypatch):
    account = register_account()
    device = _register_device(TestClient(app), account)
    monkeypatch.setattr(
        phone_router, "online_device_ids",
        lambda tenant_id, timeout=2.0: {device["id"]},
    )

    with TestClient(app) as client:
        response = client.get("/api/phone/devices", headers=_headers(account))

    assert response.status_code == 200
    body = response.json()
    assert body["gateway"] == "ok"
    assert [item["id"] for item in body["devices"]] == [device["id"]]
    assert body["devices"][0]["online"] is True
    assert body["devices"][0]["capabilities"] == ["local_read_file"]


def test_phone_invoke_rejects_a_tool_that_was_not_granted():
    account = register_account()
    device = _register_device(TestClient(app), account)

    with TestClient(app) as client:
        response = client.post(
            f"/api/phone/devices/{device['id']}/invoke",
            headers=_headers(account),
            json={"tool": "local_list_dir", "arguments": {"path": "."}},
        )

    assert response.status_code == 400
    assert "not granted" in response.json()["detail"]


def test_phone_invoke_cannot_reach_another_tenants_device():
    owner = register_account()
    other = register_account()
    device = _register_device(TestClient(app), owner)

    with TestClient(app) as client:
        response = client.post(
            f"/api/phone/devices/{device['id']}/invoke",
            headers=_headers(other),
            json={"tool": "local_read_file", "arguments": {"path": "notes.md"}},
        )

    assert response.status_code == 404


def test_phone_invoke_targets_the_device_and_records_an_audit(monkeypatch):
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    device = _register_device(TestClient(app), account)
    captured: dict = {}

    def fake_call(tenant_id_, tool, arguments, timeout_ms=None, run_id=None,
                  device_id=None):
        captured.update(tenant_id=tenant_id_, tool=tool, arguments=arguments,
                        timeout_ms=timeout_ms, run_id=run_id, device_id=device_id)
        return {"entries": ["README.md"]}

    monkeypatch.setattr(phone_router, "call_device_tool", fake_call)

    with TestClient(app) as client:
        response = client.post(
            f"/api/phone/devices/{device['id']}/invoke",
            headers=_headers(account),
            json={"tool": "local_read_file", "arguments": {"path": "notes.md"}},
        )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "device_id": device["id"], "tool": "local_read_file",
        "result": {"entries": ["README.md"]},
    }
    assert captured["device_id"] == device["id"]
    assert captured["tenant_id"] == tenant_id
    audits = _audits(tenant_id, device["id"])
    assert len(audits) == 1
    assert audits[0]["details"]["status"] == "ok"


def test_phone_invoke_reports_gateway_failures_and_audits_them(monkeypatch):
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    device = _register_device(TestClient(app), account)

    def offline(*args, **kwargs):
        raise device_tools.DeviceError(
            f"no online device with id {device['id']}"
        )

    monkeypatch.setattr(phone_router, "call_device_tool", offline)

    with TestClient(app) as client:
        response = client.post(
            f"/api/phone/devices/{device['id']}/invoke",
            headers=_headers(account),
            json={"tool": "local_read_file", "arguments": {"path": "notes.md"}},
        )

    assert response.status_code == 502
    assert "no online device" in response.json()["detail"]
    audits = _audits(tenant_id, device["id"])
    assert len(audits) == 1
    assert audits[0]["details"]["status"] == "failed"

"""设备注册接口：注册 → 握手 → 吊销/改授权。

这组用例跑在真实数据库上：设备行、能力授权、令牌派生与网关握手是一条链，
只测其中一段（比如只断言 SQL 写进去了）就证明不了"用户能自助接入"。
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from conftest import register_account
from services.api.main import app
from services.api.routers import devices as devices_router
from services.device_gateway import protocol, server as gateway_server


@pytest.fixture(autouse=True)
def _channel_secret(monkeypatch):
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "devices-api-test-secret-32-bytes-long")


@pytest.fixture(autouse=True)
def _offline_gateway(monkeypatch):
    """默认把网关当"可达但没人上线"，避免每个用例都去解析 docker 主机名。"""
    monkeypatch.setattr(devices_router, "online_device_ids", lambda tenant_id, timeout=2.0: set())
    monkeypatch.setattr(devices_router, "disconnect_device", lambda tenant_id, device_id, timeout=3.0: False)
    gateway_server.registry._sessions.clear()
    yield
    gateway_server.registry._sessions.clear()


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _register(client: TestClient, account: dict, **body) -> dict:
    response = client.post(
        "/api/devices",
        headers=_headers(account),
        json={"name": "My Mac", "platform": "darwin",
              "workspace": "/Users/me/project", "capabilities": ["local_read_file"], **body},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _approve(client: TestClient, account: dict, device_id: str) -> dict:
    response = client.post(f"/api/devices/{device_id}/approve", headers=_headers(account))
    assert response.status_code == 200, response.text
    return response.json()


def _db_row(tenant_id: str, sql: str, parameters=()):
    from services.api import database

    db = database.connect(tenant_id)
    try:
        return db.execute(sql, parameters).fetchone()
    finally:
        db.close()


def _db_all(tenant_id: str, sql: str, parameters=()):
    from services.api import database

    db = database.connect(tenant_id)
    try:
        return db.execute(sql, parameters).fetchall()
    finally:
        db.close()


def _hello(tenant_id: str, device_id: str, capabilities=("local_read_file",)) -> dict:
    return {
        "type": protocol.HELLO, "tenant": tenant_id, "device_id": device_id,
        "token": protocol.device_token(tenant_id, device_id),
        "capabilities": list(capabilities), "workspace": "/Users/me/project",
        "platform": "darwin",
    }


def test_register_creates_a_pending_pairing_request():
    """注册只表达"这台机器想接入"：状态是 pending，令牌已经可以派生。"""
    account = register_account()
    tenant_id = account["user"]["tenant_id"]

    with TestClient(app) as client:
        body = _register(client, account)

    assert body["status"] == "pending"
    assert body["capabilities"] == ["local_read_file"]
    assert body["online"] is False
    assert protocol.verify_device_token(tenant_id, body["id"], body["token"])

    row = _db_row(tenant_id, "SELECT status,workspace,created_by FROM devices WHERE id=?",
                  (body["id"],))
    assert row["status"] == "pending"
    assert row["workspace"] == "/Users/me/project"
    assert str(row["created_by"]) == account["user"]["id"]


def test_approval_activates_the_device_and_allows_the_handshake():
    """批准之前网关拒绝握手；批准之后同一个令牌就能连上——这是配对确认的定义。"""
    account = register_account()
    tenant_id = account["user"]["tenant_id"]

    with TestClient(app) as client:
        device = _register(client, account, capabilities=["local_read_file"])

        with TestClient(gateway_server.app) as gateway:
            with gateway.websocket_connect("/device/ws") as ws:
                ws.send_json(_hello(tenant_id, device["id"]))
                rejected = ws.receive_json()
                assert rejected["type"] == protocol.HELLO_REJECTED
                assert "pairing approval" in rejected["reason"]

        approved = _approve(client, account, device["id"])
        assert approved["status"] == "active"
        assert approved["capabilities"] == ["local_read_file"]

    # 设备自报两个能力，但只授权了 read_file：握手后拿到的应当是交集。
    with TestClient(gateway_server.app) as gateway:
        with gateway.websocket_connect("/device/ws") as ws:
            ws.send_json(_hello(tenant_id, device["id"], ("local_read_file", "local_list_dir")))
            hello = ws.receive_json()
            assert hello["type"] == protocol.HELLO_OK
            assert hello["capabilities"] == ["local_read_file"]

        # 连接关闭后要让服务端的 socket 协程跑完清理：直接断言会撞上竞态。
        listed = gateway.get("/internal/devices", params={"tenant_id": tenant_id},
                             headers={"X-IPX-Internal": protocol.internal_token()}).json()
        assert listed == {"devices": []}

    assert gateway_server.registry.online_all() == []


def test_a_pending_device_cannot_be_activated_through_patch():
    """把 pending 改成 active 必须走批准接口，补丁接口不能绕过配对确认。"""
    account = register_account()

    with TestClient(app) as client:
        device = _register(client, account)
        bypass = client.patch(f"/api/devices/{device['id']}", headers=_headers(account),
                              json={"status": "active"})
        assert bypass.status_code == 400
        assert "approve" in bypass.json()["detail"]

        rejected = client.post(f"/api/devices/{device['id']}/reject", headers=_headers(account))
        assert rejected.json() == {"id": device["id"], "status": "revoked"}

        again = client.post(f"/api/devices/{device['id']}/approve", headers=_headers(account))
        assert again.status_code == 409


def test_unknown_capability_is_refused_and_leaves_no_device():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]

    with TestClient(app) as client:
        response = client.post(
            "/api/devices", headers=_headers(account),
            json={"name": "Odd", "capabilities": ["run_shell"]},
        )
        assert response.status_code == 400
        assert "run_shell" in response.json()["detail"]

    assert _db_row(tenant_id, "SELECT count(*) AS n FROM devices")["n"] == 0


def test_only_a_tenant_admin_can_register_or_list():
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
        assert client.post("/api/devices", headers=_headers(account),
                           json={"name": "X", "capabilities": []}).status_code == 403
        assert client.get("/api/devices", headers=_headers(account)).status_code == 403


def test_list_reports_online_flags_and_gateway_health(monkeypatch):
    account = register_account()
    tenant_id = account["user"]["tenant_id"]

    with TestClient(app) as client:
        first = _register(client, account)
        second = _register(client, account, name="Office PC")
        _approve(client, account, first["id"])
        _approve(client, account, second["id"])

        monkeypatch.setattr(devices_router, "online_device_ids",
                            lambda tenant_id, timeout=2.0: {first["id"]})
        listed = client.get("/api/devices", headers=_headers(account)).json()
        assert listed["gateway"] == "ok"
        by_id = {item["id"]: item for item in listed["devices"]}
        assert by_id[first["id"]]["online"] is True
        assert by_id[second["id"]]["online"] is False

        monkeypatch.setattr(devices_router, "online_device_ids", lambda tenant_id, timeout=2.0: None)
        unknown = client.get("/api/devices", headers=_headers(account)).json()
        assert unknown["gateway"] == "unreachable"
        assert all(item["online"] is None for item in unknown["devices"])


def test_revoke_blocks_pairing_and_closes_the_socket(monkeypatch):
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    calls: list[str] = []

    with TestClient(app) as client:
        device = _register(client, account)
        monkeypatch.setattr(devices_router, "disconnect_device",
                            lambda tenant_id, device_id, timeout=3.0: calls.append(device_id) or True)

        revoked = client.delete(f"/api/devices/{device['id']}", headers=_headers(account)).json()
        assert revoked == {"id": device["id"], "status": "revoked", "disconnected": True}
        assert calls == [device["id"]]

        pairing = client.post(f"/api/devices/{device['id']}/token", headers=_headers(account))
        assert pairing.status_code == 409

    with TestClient(gateway_server.app) as gateway:
        with gateway.websocket_connect("/device/ws") as ws:
            ws.send_json(_hello(tenant_id, device["id"]))
            rejected = ws.receive_json()
            assert rejected["type"] == protocol.HELLO_REJECTED
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4403


def test_purge_requires_revocation_and_removes_audit_rows(monkeypatch):
    """物理删除只对已吊销设备开放，并级联清掉能力授权和调用审计。"""
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    calls: list[str] = []

    with TestClient(app) as client:
        device = _register(client, account)
        early = client.delete(f"/api/devices/{device['id']}/purge", headers=_headers(account))
        assert early.status_code == 409

        _insert_request(tenant_id, device["id"])
        client.delete(f"/api/devices/{device['id']}", headers=_headers(account))
        monkeypatch.setattr(devices_router, "disconnect_device",
                            lambda tenant_id, device_id, timeout=3.0: calls.append(device_id) or True)
        purged = client.delete(f"/api/devices/{device['id']}/purge", headers=_headers(account))

    assert purged.status_code == 200, purged.text
    assert purged.json() == {"id": device["id"], "deleted": True, "disconnected": True}
    assert calls == [device["id"]]
    assert _db_row(tenant_id, "SELECT count(*) AS n FROM devices WHERE id=?",
                   (device["id"],))["n"] == 0
    assert _db_row(tenant_id, "SELECT count(*) AS n FROM device_capabilities WHERE device_id=?",
                   (device["id"],))["n"] == 0
    assert _db_row(tenant_id, "SELECT count(*) AS n FROM device_requests WHERE device_id=?",
                   (device["id"],))["n"] == 0


def test_patch_updates_fields_and_can_revoke():
    account = register_account()

    with TestClient(app) as client:
        device = _register(client, account)
        _approve(client, account, device["id"])
        updated = client.patch(
            f"/api/devices/{device['id']}", headers=_headers(account),
            json={"name": "Renamed", "workspace": "/Users/me/other"},
        ).json()
        assert updated["name"] == "Renamed"
        assert updated["workspace"] == "/Users/me/other"
        assert updated["status"] == "active"

        revoked = client.patch(f"/api/devices/{device['id']}", headers=_headers(account),
                               json={"status": "revoked"}).json()
        assert revoked["status"] == "revoked"

        empty = client.patch(f"/api/devices/{device['id']}", headers=_headers(account), json={})
        assert empty.status_code == 400


def test_capabilities_are_replaced_not_merged():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]

    with TestClient(app) as client:
        device = _register(client, account, capabilities=["local_read_file", "local_list_dir"])
        replaced = client.put(
            f"/api/devices/{device['id']}/capabilities", headers=_headers(account),
            json={"capabilities": ["local_list_dir"]},
        ).json()
        assert replaced["capabilities"] == ["local_list_dir"]
        assert replaced["reconnect_required"] is True

        still_unknown = client.put(
            f"/api/devices/{device['id']}/capabilities", headers=_headers(account),
            json={"capabilities": ["nope"]},
        )
        assert still_unknown.status_code == 400

    rows = _db_all(tenant_id,
                   "SELECT tool_name FROM device_capabilities WHERE device_id=? ORDER BY tool_name",
                   (device["id"],))
    assert [row["tool_name"] for row in rows] == ["local_list_dir"]


def test_a_device_belongs_to_one_tenant_only():
    owner = register_account(tenant_name="Owner Tenant")
    other = register_account(tenant_name="Other Tenant")

    with TestClient(app) as client:
        device = _register(client, owner)
        assert client.patch(f"/api/devices/{device['id']}", headers=_headers(other),
                            json={"name": "stolen"}).status_code == 404
        assert client.delete(f"/api/devices/{device['id']}",
                             headers=_headers(other)).status_code == 404
        assert client.get("/api/devices", headers=_headers(other)).json()["devices"] == []


def test_registering_requires_an_authenticated_caller():
    with TestClient(app) as client:
        assert client.get("/api/devices").status_code == 401


def _insert_request(tenant_id: str, device_id: str, *, age_seconds: int = 0,
                    tool: str = "local_read_file", status: str = "ok",
                    arguments: dict | None = None, error: str | None = None,
                    result_bytes: int = 12) -> str:
    """写一条网关才会产生的下发审计；管理端接口只读它。"""
    import json
    from datetime import UTC, datetime, timedelta

    from services.api import database

    request_id = str(uuid.uuid4())
    created = datetime.now(UTC) - timedelta(seconds=age_seconds)
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO device_requests(id,tenant_id,device_id,tool_name,status,arguments_json,"
            "result_bytes,error,created_at,completed_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (request_id, tenant_id, device_id, tool, status,
             json.dumps(arguments or {"path": "notes.md"}), result_bytes, error,
             created, created + timedelta(milliseconds=50)),
        )
        db.commit()
    finally:
        db.close()
    return request_id


def test_device_requests_are_listed_newest_first_with_decoded_arguments():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]

    with TestClient(app) as client:
        device = _register(client, account)
        older = _insert_request(tenant_id, device["id"], age_seconds=120,
                                arguments={"path": "old.md"}, result_bytes=7)
        newer = _insert_request(tenant_id, device["id"], age_seconds=5, status="failed",
                                tool="local_list_dir", error="workspace escape refused",
                                result_bytes=0)

        body = client.get(f"/api/devices/{device['id']}/requests",
                          headers=_headers(account)).json()

    assert body["device_id"] == device["id"]
    assert [item["id"] for item in body["requests"]] == [newer, older]
    latest = body["requests"][0]
    assert latest["tool_name"] == "local_list_dir"
    assert latest["status"] == "failed"
    assert latest["error"] == "workspace escape refused"
    assert latest["arguments"] == {"path": "notes.md"}
    # 耗时由 created_at/completed_at 算出，不额外存列。
    assert latest["duration_ms"] == 50
    assert body["requests"][1]["arguments"] == {"path": "old.md"}
    assert body["requests"][1]["result_bytes"] == 7


def test_device_requests_can_be_filtered_and_limited():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]

    with TestClient(app) as client:
        device = _register(client, account)
        _insert_request(tenant_id, device["id"], age_seconds=30)
        _insert_request(tenant_id, device["id"], age_seconds=20, status="offline", error="no online device")
        _insert_request(tenant_id, device["id"], age_seconds=10, status="timeout", error="timed out")

        offline = client.get(f"/api/devices/{device['id']}/requests?status=offline",
                             headers=_headers(account)).json()["requests"]
        assert [item["status"] for item in offline] == ["offline"]

        limited = client.get(f"/api/devices/{device['id']}/requests?limit=2",
                             headers=_headers(account)).json()["requests"]
        assert len(limited) == 2

        invalid = client.get(f"/api/devices/{device['id']}/requests?status=bogus",
                             headers=_headers(account))
        assert invalid.status_code == 400


def test_device_requests_are_tenant_scoped_and_admin_only():
    owner = register_account(tenant_name="Owner Tenant")
    other = register_account(tenant_name="Other Tenant")
    tenant_id = owner["user"]["tenant_id"]

    with TestClient(app) as client:
        device = _register(client, owner)
        _insert_request(tenant_id, device["id"])

        assert client.get(f"/api/devices/{device['id']}/requests",
                          headers=_headers(other)).status_code == 404

    from services.api import database

    db = database.connect(tenant_id)
    try:
        db.execute("DELETE FROM user_roles WHERE tenant_id=? AND user_id=?",
                   (tenant_id, owner["user"]["id"]))
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        assert client.get(f"/api/devices/{device['id']}/requests",
                          headers=_headers(owner)).status_code == 403

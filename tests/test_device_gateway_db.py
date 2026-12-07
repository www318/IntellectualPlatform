"""设备网关对着真实 PostgreSQL 的行为：迁移、握手、心跳时间与审计行。

握手要读 ``devices`` / ``device_capabilities``，调用结束要写 ``device_requests``；
这三张表都由 ``V046__devices_and_local_tools.sql`` 建出来，所以这组用例同时是
那条迁移的验收：表、约束、RLS 与唯一键少一个，握手就会失败。
"""
from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from conftest import register_account
from services.device_gateway import protocol, server


@pytest.fixture(autouse=True)
def _channel_secret(monkeypatch):
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "device-gateway-db-test-secret-32-bytes")


@pytest.fixture(autouse=True)
def _empty_registry():
    server.registry._sessions.clear()
    yield
    server.registry._sessions.clear()


def _insert_device(tenant_id: str, user_id: str, capabilities=("local_read_file",),
                   status: str = "active") -> str:
    from services.api import database

    device_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO devices(id,tenant_id,name,platform,status,workspace,fingerprint,created_by) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (device_id, tenant_id, "My laptop", "darwin", status,
             "/Users/me/project", "", user_id),
        )
        for tool in capabilities:
            db.execute(
                "INSERT INTO device_capabilities(tenant_id,device_id,tool_name,granted) "
                "VALUES(?,?,?,TRUE)",
                (tenant_id, device_id, tool),
            )
        db.commit()
    finally:
        db.close()
    return device_id


def _fetch_one(tenant_id: str, sql: str, parameters=()):
    from services.api import database

    db = database.connect(tenant_id)
    try:
        return db.execute(sql, parameters).fetchone()
    finally:
        db.close()


def _fetch_all(tenant_id: str, sql: str, parameters=()):
    from services.api import database

    db = database.connect(tenant_id)
    try:
        return db.execute(sql, parameters).fetchall()
    finally:
        db.close()


def _hello(tenant_id: str, device_id: str) -> dict:
    return {
        "type": protocol.HELLO, "tenant": tenant_id, "device_id": device_id,
        "token": protocol.device_token(tenant_id, device_id),
        "capabilities": ["local_read_file"], "workspace": "/Users/me/project",
        "platform": "darwin",
    }


def test_device_publishes_catalog_over_the_authenticated_channel():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    device_id = _insert_device(tenant_id, account["user"]["id"])
    tool_name = f"device_{device_id[:8]}_files_read_file"
    hello = _hello(tenant_id, device_id)
    hello["features"] = [protocol.LOCAL_MCP_CATALOG_FEATURE]

    with TestClient(server.app) as client:
        with client.websocket_connect("/device/ws") as ws:
            ws.send_json(hello)
            accepted = ws.receive_json()
            assert accepted["features"] == [protocol.LOCAL_MCP_CATALOG_FEATURE]

            ws.send_json({
                "type": protocol.CATALOG,
                "catalog": {
                    "revision": 1,
                    "services": [{
                        "local_service_id": "files",
                        "tools": [{
                            "remote_name": "read_file",
                            "description": "read a file",
                            "input_schema": {"type": "object"},
                            "risk_level": "LOW",
                        }],
                    }],
                },
            })
            ack = ws.receive_json()
            assert ack["type"] == protocol.CATALOG_OK, ack
            assert ack["revision"] == 1
            assert ack["added"] == [tool_name]

            # 旧 revision 重放必须被拒绝，且不会覆盖已发布目录。
            ws.send_json({
                "type": protocol.CATALOG,
                "catalog": {"revision": 1, "services": []},
            })
            stale = ws.receive_json()
            assert stale["type"] == protocol.CATALOG_REJECTED
            assert stale["code"] == "STALE_REVISION"

    row = _fetch_one(
        tenant_id,
        "SELECT enabled,transport FROM tool_definitions WHERE tenant_id=? AND name=?",
        (tenant_id, tool_name),
    )
    assert row["enabled"] is True
    assert row["transport"] == "device"
    route = _fetch_one(
        tenant_id,
        "SELECT r.local_service_id,r.remote_name,r.revision FROM device_tool_routes r "
        "JOIN tool_definitions t ON t.id=r.tool_id "
        "WHERE t.tenant_id=? AND t.name=?",
        (tenant_id, tool_name),
    )
    assert (route["local_service_id"], route["remote_name"], route["revision"]) == (
        "files", "read_file", 1,
    )


def test_catalog_frame_requires_the_negotiated_feature():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    device_id = _insert_device(tenant_id, account["user"]["id"])

    with TestClient(server.app) as client:
        with client.websocket_connect("/device/ws") as ws:
            ws.send_json(_hello(tenant_id, device_id))
            ws.receive_json()
            ws.send_json({
                "type": protocol.CATALOG,
                "catalog": {"revision": 1, "services": []},
            })
            rejected = ws.receive_json()
            assert rejected["type"] == protocol.CATALOG_REJECTED
            assert rejected["code"] == "CATALOG_UNSUPPORTED"


def test_handshake_stamps_last_seen_and_registers_the_granted_capabilities():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    device_id = _insert_device(tenant_id, account["user"]["id"])

    with TestClient(server.app) as client:
        with client.websocket_connect("/device/ws") as ws:
            ws.send_json(_hello(tenant_id, device_id))
            hello = ws.receive_json()
            assert hello == {
                "type": protocol.HELLO_OK, "device_id": device_id,
                "capabilities": ["local_read_file"],
                "features": [],
            }

            # 握手成功即写心跳时间，不用等设备发 ping。
            row = _fetch_one(tenant_id, "SELECT last_seen_at,workspace,platform "
                                        "FROM devices WHERE id=?", (device_id,))
            assert row["last_seen_at"] is not None
            assert row["workspace"] == "/Users/me/project"
            assert row["platform"] == "darwin"

            ws.send_json({"type": protocol.PING})
            assert ws.receive_json() == {"type": protocol.PONG}

        devices = client.get("/internal/devices", params={"tenant_id": tenant_id},
                             headers={"X-IPX-Internal": protocol.internal_token()}).json()
        # 连接关闭后在线表必须清空，否则后续调用会被投递到已经断开的 socket。
        assert devices == {"devices": []}

    assert server.registry.online_all() == []


def test_a_revoked_device_is_refused_even_with_a_valid_token():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    device_id = _insert_device(tenant_id, account["user"]["id"], status="revoked")

    with TestClient(server.app) as client:
        with client.websocket_connect("/device/ws") as ws:
            ws.send_json(_hello(tenant_id, device_id))
            rejected = ws.receive_json()
            assert rejected["type"] == protocol.HELLO_REJECTED
            assert "revoked" in rejected["reason"]
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4403

    assert server.registry.online_all() == []


def test_a_pending_device_is_refused_until_pairing_is_approved():
    """注册产生的待批准设备：令牌有效，但网关不让它上线，也不写心跳。"""
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    device_id = _insert_device(tenant_id, account["user"]["id"], status="pending")

    with TestClient(server.app) as client:
        with client.websocket_connect("/device/ws") as ws:
            ws.send_json(_hello(tenant_id, device_id))
            rejected = ws.receive_json()
            assert rejected["type"] == protocol.HELLO_REJECTED
            assert "pairing approval" in rejected["reason"]
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4403

    row = _fetch_one(tenant_id, "SELECT last_seen_at FROM devices WHERE id=?", (device_id,))
    assert row["last_seen_at"] is None
    assert server.registry.online_all() == []


def test_a_device_without_any_granted_capability_is_refused():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    device_id = _insert_device(tenant_id, account["user"]["id"], capabilities=())

    with TestClient(server.app) as client:
        with client.websocket_connect("/device/ws") as ws:
            ws.send_json(_hello(tenant_id, device_id))
            assert ws.receive_json()["reason"].startswith("no granted capability")

    assert server.registry.online_all() == []


def test_an_invoke_with_no_online_device_is_audited_without_a_device_id():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]

    with TestClient(server.app) as client:
        response = client.post(
            "/internal/invoke",
            headers={"X-IPX-Internal": protocol.internal_token()},
            json={
                "tenant_id": tenant_id, "tool": "local_read_file",
                "arguments": {"path": "notes.md"}, "timeout_ms": 1000,
            },
        )
        assert response.status_code == 404

    row = _fetch_one(
        tenant_id,
        "SELECT device_id,status,tool_name,result_bytes,error,arguments_json "
        "FROM device_requests WHERE tenant_id=?",
        (tenant_id,),
    )
    assert row is not None, "a failed dispatch must still leave an audit row"
    assert row["status"] == "offline"
    assert row["device_id"] is None
    assert row["tool_name"] == "local_read_file"
    assert row["result_bytes"] == 0
    assert row["error"]
    # 连接层把 jsonb 读成文本（见 database.connect 的 set_json_loads），所以这里
    # 解析一次：解析结果是对象才说明存进去的是 JSON 文档，而不是被转义过的字符串。
    assert json.loads(row["arguments_json"]) == {"path": "notes.md"}


def test_a_new_tenant_gets_local_tools_and_only_command_is_bound_for_approval():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]

    rows = _fetch_all(
        tenant_id,
        "SELECT name,version,risk_level FROM tool_definitions "
        "WHERE tenant_id=? AND transport='device' AND name LIKE 'local_%' ORDER BY name",
        (tenant_id,),
    )
    assert [(row["name"], row["version"], row["risk_level"]) for row in rows] == [
        ("local_apply_patch", "1.0.0", "HIGH"),
        ("local_list_dir", "1.0.0", "LOW"),
        ("local_read_file", "1.0.0", "LOW"),
        ("local_run_command", "1.0.0", "HIGH"),
        ("local_search_files", "1.0.0", "LOW"),
        ("local_write_file", "1.0.0", "HIGH"),
    ]
    # 只读工具可以绑定到预设且无需审批：真正的门槛是设备在线且已授权。
    # 写入/命令类工具必须逐次审批。这里按安全语义断言，而不是锁定绑定行数：
    # 预设会随产品演进调整，但「只读免审批、写入/命令强制审批」不能放宽。
    bound = _fetch_all(
        tenant_id,
        "SELECT t.name,b.requires_approval FROM agent_tool_bindings b "
        "JOIN tool_definitions t ON t.id=b.tool_id "
        "WHERE b.tenant_id=? AND t.transport='device' AND t.name LIKE 'local_%' "
        "ORDER BY t.name",
        (tenant_id,),
    )
    bound_names = {row["name"] for row in bound}
    assert bound_names == {
        "local_apply_patch", "local_list_dir", "local_read_file",
        "local_run_command", "local_search_files", "local_write_file",
    }, bound_names
    read_only = {"local_list_dir", "local_read_file", "local_search_files"}
    for row in bound:
        expected = row["name"] not in read_only
        assert bool(row["requires_approval"]) is expected, (
            f"{row['name']} requires_approval should be {expected}"
        )


def test_computer_use_foreground_switch_is_always_approved():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    row = _fetch_one(
        tenant_id,
        "SELECT t.risk_level,b.requires_approval FROM tool_definitions t "
        "JOIN agent_tool_bindings b ON b.tool_id=t.id AND b.tenant_id=t.tenant_id "
        "WHERE t.tenant_id=? AND t.name='computer_focus_app' AND b.enabled=TRUE",
        (tenant_id,),
    )
    assert row is not None
    assert row["risk_level"] == "HIGH"
    assert bool(row["requires_approval"]) is True

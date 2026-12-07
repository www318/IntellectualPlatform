"""设备网关：帧格式、在线表分发与 WebSocket 握手。

这一层不碰数据库：握手要读的 ``devices`` / ``device_capabilities`` 以及审计写入
都被替换成内存实现，所以整组用例可以在 ``IPX_UNIT_ONLY=1`` 下秒级跑完。
"""
from __future__ import annotations

import asyncio
import uuid

import pytest
from starlette.websockets import WebSocketDisconnect

from services.device_gateway import protocol, server
from services.device_gateway.registry import (
    DeviceFailed,
    DeviceRegistry,
    DeviceSession,
    DeviceTimeout,
    DeviceUnavailable,
    registry,
)


@pytest.fixture(autouse=True)
def _channel_secret(monkeypatch):
    # device_token / internal_token 都从这个密钥派生。
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "device-gateway-test-secret-32-bytes")


@pytest.fixture(autouse=True)
def _empty_registry():
    registry._sessions.clear()
    yield
    registry._sessions.clear()


def _session(tenant_id: str, device_id: str, capabilities: set[str], sent: list) -> DeviceSession:
    async def send(frame: dict) -> None:
        sent.append(frame)

    return DeviceSession(
        device_id=device_id, tenant_id=tenant_id, workspace="/workspace",
        platform="darwin", capabilities=capabilities, send=send,
    )


def test_device_token_is_deterministic_and_scoped_to_device():
    token = protocol.device_token("tenant-a", "device-1")
    assert token == protocol.device_token("tenant-a", "device-1")
    assert token != protocol.device_token("tenant-a", "device-2")
    assert token != protocol.device_token("tenant-b", "device-1")

    assert protocol.verify_device_token("tenant-a", "device-1", token)
    assert not protocol.verify_device_token("tenant-a", "device-1", token[:-1])
    assert not protocol.verify_device_token("tenant-a", "device-1", "")


def test_internal_token_is_not_a_device_token():
    assert protocol.verify_internal(protocol.internal_token())
    assert protocol.internal_token() != protocol.device_token("t", "d")
    assert not protocol.verify_internal("")


@pytest.mark.parametrize("raw", ["not json", "[1,2]", '{"type":1}', "{}"])
def test_protocol_rejects_malformed_frames(raw):
    with pytest.raises(protocol.FrameError):
        protocol.decode(raw)


def test_protocol_rejects_oversized_frame():
    with pytest.raises(protocol.FrameError):
        protocol.encode({"type": "result", "result": "x" * (protocol.MAX_FRAME_BYTES + 1)})


def test_registry_forwards_catalog_route_to_the_device():
    sent: list[dict] = []
    session = _session("t1", "d1", {"device_abc_files_read"}, sent)
    registry.register(session)
    route = {
        "device_id": "d1", "local_service_id": "files", "remote_name": "read_file",
        "revision": 3, "schema_digest": "digest",
    }

    async def run():
        task = asyncio.create_task(
            registry.invoke("t1", "device_abc_files_read", {"path": "/tmp"}, 5_000,
                            session=session, route=route)
        )
        await asyncio.sleep(0)
        frame = sent[-1]
        assert frame["route"] == route
        assert registry.deliver(session, frame["request_id"], {"ok": True, "result": {"ok": 1}})
        return await task

    assert asyncio.run(run()) == {"ok": 1}


def test_registry_picks_the_least_loaded_capable_device():
    registry.register(_session("t1", "d1", {"local_read_file"}, []))
    busy = _session("t1", "d2", {"local_read_file"}, [])
    busy.pending["x"] = object()  # 占一个 pending，让它成为更差的选择
    registry.register(busy)
    registry.register(_session("t1", "d3", {"other_tool"}, []))
    registry.register(_session("t2", "d4", {"local_read_file"}, []))

    picked = registry.pick("t1", "local_read_file")
    assert picked is not None and picked.device_id == "d1"
    assert registry.pick("t1", "missing_tool") is None
    assert registry.pick("t3", "local_read_file") is None
    assert len(registry.online_all()) == 4
    assert [item.device_id for item in registry.online("t1")] == ["d1", "d2", "d3"]


def test_invoke_round_trip_through_deliver():
    async def scenario():
        sent: list = []
        local = DeviceRegistry()
        session = _session("t1", "d1", {"local_read_file"}, sent)
        local.register(session)

        async def answer():
            while not sent:
                await asyncio.sleep(0)
            frame = sent[0]
            assert frame["type"] == protocol.INVOKE
            assert frame["tool"] == "local_read_file"
            assert frame["arguments"] == {"path": "notes.md"}
            assert frame["deadline_ms"] == 5_000
            local.deliver(session, frame["request_id"], {"ok": True, "result": {"content": "hi"}})

        task = asyncio.create_task(answer())
        result = await local.invoke("t1", "local_read_file", {"path": "notes.md"}, 5_000)
        await task
        assert result == {"content": "hi"}
        assert session.pending == {}
        return sent

    sent = asyncio.run(scenario())
    assert len(sent) == 1


def test_invoke_timeout_frees_the_pending_slot():
    async def scenario():
        local = DeviceRegistry()
        session = _session("t1", "d1", {"local_read_file"}, [])
        local.register(session)
        with pytest.raises(DeviceTimeout):
            await local.invoke("t1", "local_read_file", {}, 20)
        return session

    assert asyncio.run(scenario()).pending == {}


def test_invoke_maps_device_error_to_device_failed():
    async def scenario():
        sent: list = []
        local = DeviceRegistry()
        session = _session("t1", "d1", {"local_read_file"}, sent)
        local.register(session)

        async def answer():
            while not sent:
                await asyncio.sleep(0)
            local.deliver(session, sent[0]["request_id"],
                          {"ok": False, "error": "permission denied"})

        task = asyncio.create_task(answer())
        try:
            with pytest.raises(DeviceFailed, match="permission denied"):
                await local.invoke("t1", "local_read_file", {}, 5_000)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_invoke_without_a_capable_device_is_unavailable():
    async def scenario():
        local = DeviceRegistry()
        local.register(_session("t1", "d1", {"other_tool"}, []))
        with pytest.raises(DeviceUnavailable):
            await local.invoke("t1", "local_read_file", {}, 1_000)

        # 显式指定会话也不能绕过能力校验。
        with pytest.raises(DeviceUnavailable):
            await local.invoke("t1", "local_read_file", {}, 1_000,
                               session=local.online("t1")[0])

    asyncio.run(scenario())


def test_unknown_result_does_not_crash_the_connection():
    local = DeviceRegistry()
    session = _session("t1", "d1", {"local_read_file"}, [])
    local.register(session)
    assert local.deliver(session, "no-such-request", {"type": "result", "ok": True}) is False


def _client(monkeypatch, status: str = "active", granted=("local_read_file",)):
    from fastapi.testclient import TestClient

    monkeypatch.setattr(
        server, "_load_device",
        lambda tenant_id, device_id: ({"id": device_id, "status": status}, set(granted)),
    )
    monkeypatch.setattr(server, "_touch_device", lambda *a, **k: None)
    monkeypatch.setattr(server, "_record_request", lambda *a, **k: None)
    return TestClient(server.app)


def test_websocket_handshake_ping_and_disconnect(monkeypatch):
    tenant_id, device_id = str(uuid.uuid4()), str(uuid.uuid4())
    token = protocol.device_token(tenant_id, device_id)

    with _client(monkeypatch) as client:
        with client.websocket_connect("/device/ws") as ws:
            ws.send_json({
                "type": protocol.HELLO, "tenant": tenant_id, "device_id": device_id,
                "token": token, "capabilities": ["local_read_file", "not_granted"],
                "workspace": "/workspace", "platform": "darwin",
            })
            hello = ws.receive_json()
            # 设备自报的能力必须与服务端授权取交集。
            assert hello == {
                "type": protocol.HELLO_OK, "device_id": device_id,
                "capabilities": ["local_read_file"],
                "features": [],
            }

            ws.send_json({"type": protocol.PING})
            assert ws.receive_json() == {"type": protocol.PONG}

            # 未知 request_id 的 result 只记日志，连接继续可用。
            ws.send_json({"type": protocol.RESULT, "request_id": "unknown", "ok": True})
            ws.send_json({"type": protocol.PING})
            assert ws.receive_json() == {"type": protocol.PONG}

            online = client.get(
                "/internal/devices", params={"tenant_id": tenant_id},
                headers={"X-IPX-Internal": protocol.internal_token()},
            ).json()["devices"]
            assert online[0]["device_id"] == device_id
            assert online[0]["capabilities"] == ["local_read_file"]

        assert registry.online_all() == []


def test_websocket_rejects_a_bad_token(monkeypatch):
    tenant_id = str(uuid.uuid4())

    with _client(monkeypatch) as client:
        with client.websocket_connect("/device/ws") as ws:
            ws.send_json({
                "type": protocol.HELLO, "tenant": tenant_id,
                "device_id": str(uuid.uuid4()), "token": "nope",
                "capabilities": ["local_read_file"],
            })
            assert ws.receive_json()["type"] == protocol.HELLO_REJECTED
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4403

    assert registry.online_all() == []


def test_websocket_rejects_a_revoked_device(monkeypatch):
    tenant_id, device_id = str(uuid.uuid4()), str(uuid.uuid4())

    with _client(monkeypatch, status="revoked") as client:
        with client.websocket_connect("/device/ws") as ws:
            ws.send_json({
                "type": protocol.HELLO, "tenant": tenant_id, "device_id": device_id,
                "token": protocol.device_token(tenant_id, device_id),
                "capabilities": ["local_read_file"],
            })
            rejected = ws.receive_json()
            assert rejected["type"] == protocol.HELLO_REJECTED
            assert "revoked" in rejected["reason"]

    assert registry.online_all() == []


def test_websocket_rejects_when_no_capability_overlaps(monkeypatch):
    tenant_id, device_id = str(uuid.uuid4()), str(uuid.uuid4())

    with _client(monkeypatch, granted=("other_tool",)) as client:
        with client.websocket_connect("/device/ws") as ws:
            ws.send_json({
                "type": protocol.HELLO, "tenant": tenant_id, "device_id": device_id,
                "token": protocol.device_token(tenant_id, device_id),
                "capabilities": ["local_read_file"],
            })
            assert ws.receive_json()["reason"].startswith("no granted capability")

    assert registry.online_all() == []


def test_invoke_endpoint_requires_the_internal_token(monkeypatch):
    with _client(monkeypatch) as client:
        response = client.post("/internal/invoke", json={
            "tenant_id": str(uuid.uuid4()), "tool": "local_read_file", "arguments": {},
        })
        assert response.status_code == 403
        assert client.get("/internal/devices", params={"tenant_id": "t"}).status_code == 403


def test_invoke_endpoint_targets_the_requested_device(monkeypatch):
    sent: dict[str, list] = {"d1": [], "d2": []}
    sessions: dict[str, DeviceSession] = {}

    def answering(device_id: str) -> DeviceSession:
        async def send(frame: dict) -> None:
            sent[device_id].append(frame)
            # 请求的 future 在 send 之前已经登记，可以在同一个事件循环里直接交付。
            registry.deliver(sessions[device_id], frame["request_id"],
                             {"ok": True, "result": {"device": device_id}})

        return DeviceSession(
            device_id=device_id, tenant_id="t1", workspace="/workspace",
            platform="darwin", capabilities={"local_read_file"}, send=send,
        )

    for name in ("d1", "d2"):
        sessions[name] = answering(name)
        registry.register(sessions[name])

    with _client(monkeypatch) as client:
        response = client.post(
            "/internal/invoke",
            headers={"X-IPX-Internal": protocol.internal_token()},
            json={
                "tenant_id": "t1", "tool": "local_read_file",
                "arguments": {"path": "notes.md"}, "timeout_ms": 1000,
                "device_id": "d1",
            },
        )

    assert response.status_code == 200
    assert response.json() == {"result": {"device": "d1"}, "device_id": "d1"}
    assert len(sent["d1"]) == 1
    assert sent["d2"] == []


def test_invoke_endpoint_does_not_fall_back_when_the_named_device_is_offline(monkeypatch):
    registry.register(_session("t1", "d1", {"local_read_file"}, []))

    with _client(monkeypatch) as client:
        response = client.post(
            "/internal/invoke",
            headers={"X-IPX-Internal": protocol.internal_token()},
            json={
                "tenant_id": "t1", "tool": "local_read_file",
                "arguments": {}, "timeout_ms": 1000, "device_id": "d2",
            },
        )

    # 不能因为 d1 在线就把点名给 d2 的调用改投到 d1。
    assert response.status_code == 404


def test_invoke_endpoint_reports_offline_devices(monkeypatch):
    with _client(monkeypatch) as client:
        response = client.post(
            "/internal/invoke",
            headers={"X-IPX-Internal": protocol.internal_token()},
            json={
                "tenant_id": str(uuid.uuid4()), "tool": "local_read_file",
                "arguments": {"path": "notes.md"}, "timeout_ms": 1000,
            },
        )
        assert response.status_code == 404


def test_invoke_body_rejects_out_of_range_timeouts(monkeypatch):
    with _client(monkeypatch) as client:
        response = client.post(
            "/internal/invoke",
            headers={"X-IPX-Internal": protocol.internal_token()},
            json={"tenant_id": "t", "tool": "local_read_file", "timeout_ms": 10},
        )
        assert response.status_code == 422


def test_health_reports_online_device_count(monkeypatch):
    registry.register(_session("t1", "d1", {"local_read_file"}, []))
    with _client(monkeypatch) as client:
        assert client.get("/health").json() == {"status": "ok", "devices": 1}


class _FakeResponse:
    def __init__(self, status_code: int, body) -> None:
        self.status_code = status_code
        self._body = body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def test_call_device_tool_posts_to_the_gateway(monkeypatch):
    from services.agent_runtime import device_tools

    captured: dict = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured.update(url=url, json=json, headers=headers, timeout=timeout)
        return _FakeResponse(200, {"result": {"content": "hi"}, "device_id": "d1"})

    monkeypatch.setenv("IPX_DEVICE_GATEWAY_URL", "http://gateway:8110/")
    monkeypatch.setattr(device_tools.httpx, "post", fake_post)

    result = device_tools.call_device_tool(
        "t1", "local_read_file", {"path": "notes.md"}, 5_000, run_id="run-1",
    )
    assert result == {"content": "hi"}
    assert captured["url"] == "http://gateway:8110/internal/invoke"
    assert captured["json"] == {
        "tenant_id": "t1", "tool": "local_read_file",
        "arguments": {"path": "notes.md"}, "timeout_ms": 5_000, "run_id": "run-1",
    }
    assert protocol.verify_internal(captured["headers"]["X-IPX-Internal"])


def test_call_device_tool_can_target_a_device(monkeypatch):
    from services.agent_runtime import device_tools

    captured: dict = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured.update(json=json)
        return _FakeResponse(200, {"result": {"content": "hi"}, "device_id": "d1"})

    monkeypatch.setattr(device_tools.httpx, "post", fake_post)
    device_tools.call_device_tool(
        "t1", "local_read_file", {"path": "notes.md"}, 5_000, device_id="d1",
    )
    assert captured["json"]["device_id"] == "d1"


@pytest.mark.parametrize("status_code", [404, 502, 504, 500])
def test_call_device_tool_turns_gateway_errors_into_device_errors(monkeypatch, status_code):
    from services.agent_runtime import device_tools

    monkeypatch.setattr(
        device_tools.httpx, "post",
        lambda *a, **k: _FakeResponse(status_code, {"detail": "device said no"}),
    )
    with pytest.raises(device_tools.DeviceError, match="device said no"):
        device_tools.call_device_tool("t1", "local_read_file", {})


def test_call_device_tool_rejects_a_result_less_body(monkeypatch):
    from services.agent_runtime import device_tools

    monkeypatch.setattr(
        device_tools.httpx, "post", lambda *a, **k: _FakeResponse(200, {"device_id": "d1"}),
    )
    with pytest.raises(device_tools.DeviceError, match="no result"):
        device_tools.call_device_tool("t1", "local_read_file", {})


def test_call_device_tool_reports_an_unreachable_gateway(monkeypatch):
    import httpx

    from services.agent_runtime import device_tools

    def boom(*a, **k):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(device_tools.httpx, "post", boom)
    with pytest.raises(device_tools.DeviceError, match="unreachable"):
        device_tools.call_device_tool("t1", "local_read_file", {})


class _FakeResult:
    def __init__(self, row) -> None:
        self._row = row

    def fetchone(self):
        return self._row


class _FakeDb:
    """只回答 executor 需要的两条 SELECT，避免为一个分支起数据库。"""

    def __init__(self, tool_row: dict, binding=None, route=None) -> None:
        self.tool_row = tool_row
        self.binding = binding
        self.route = route
        self.commits = 0

    def execute(self, sql: str, params=()):
        if "FROM device_tool_routes" in sql:
            return _FakeResult(self.route)
        if "FROM tool_definitions" in sql:
            return _FakeResult(self.tool_row)
        if "FROM agent_tool_bindings" in sql:
            return _FakeResult(self.binding)
        raise AssertionError(f"unexpected query: {sql}")

    def commit(self) -> None:
        self.commits += 1


def _device_tool_row() -> dict:
    return {
        "id": "tool-1", "name": "local_read_file", "transport": "device",
        "risk_level": "LOW", "enabled": True, "server_id": None,
    }


def test_agent_executor_sends_device_tools_to_the_gateway(monkeypatch):
    from services.agent_runtime import device_tools, execution
    from services.agent_runtime.orchestrator import PlanStep

    captured: dict = {}

    def fake_call(tenant_id, tool_name, arguments, timeout_ms=None, run_id=None,
                  device_id=None, route=None, execution_context=None):
        captured.update(tenant_id=tenant_id, tool=tool_name, arguments=arguments,
                        timeout_ms=timeout_ms, run_id=run_id)
        return {"content": "hi"}

    monkeypatch.setattr(device_tools, "call_device_tool", fake_call)
    executor = execution.make_executor(
        _FakeDb(_device_tool_row()), "t1", {"agent_id": "a1", "user_id": "u1"}, "secret",
        run_id="run-1",
    )

    result = asyncio.run(executor(PlanStep(step_id="s1", tool="local_read_file"),
                                  {"path": "notes.md"}))

    assert result == {"content": "hi"}
    assert captured == {
        "tenant_id": "t1", "tool": "local_read_file",
        "arguments": {"path": "notes.md"},
        # 设备期限严格小于这一步 30s 的总预算。
        "timeout_ms": 29_500, "run_id": "run-1",
    }


def test_agent_executor_passes_catalog_route_to_the_gateway(monkeypatch):
    from services.agent_runtime import device_tools, execution
    from services.agent_runtime.orchestrator import PlanStep

    route = {
        "device_id": "device-1", "local_service_id": "files",
        "remote_name": "read_file", "revision": 3, "schema_digest": "digest",
    }
    captured: dict = {}

    def fake_call(tenant_id, tool_name, arguments, timeout_ms=None, run_id=None,
                  device_id=None, route=None, execution_context=None):
        captured.update(device_id=device_id, route=route)
        return {"ok": True}

    monkeypatch.setattr(device_tools, "call_device_tool", fake_call)
    executor = execution.make_executor(
        _FakeDb(_device_tool_row(), route={**route, "name": "local_read_file"}),
        "t1", {"agent_id": "a1", "user_id": "u1"}, "secret", run_id="run-1",
    )
    result = asyncio.run(executor(PlanStep(step_id="s1", tool="local_read_file"),
                                  {"path": "notes.md"}))
    assert result == {"ok": True}
    assert captured["device_id"] == "device-1"
    assert captured["route"]["local_service_id"] == "files"
    assert captured["route"]["remote_name"] == "read_file"
    assert captured["route"]["revision"] == 3


def test_agent_executor_marks_an_offline_device_non_retryable(monkeypatch):
    from services.agent_runtime import device_tools, execution
    from services.agent_runtime.orchestrator import PlanStep, TransientToolError

    def offline(*a, **k):
        raise device_tools.DeviceError("no online device provides local_read_file")

    monkeypatch.setattr(device_tools, "call_device_tool", offline)
    executor = execution.make_executor(
        _FakeDb(_device_tool_row()), "t1", {"agent_id": "a1", "user_id": "u1"}, "secret",
    )

    with pytest.raises(TransientToolError) as error:
        asyncio.run(executor(PlanStep(step_id="s1", tool="local_read_file"), {}))

    assert error.value.reason == "device_unavailable"
    # 否则设备不在线时编排器会把同一次本地调用重发三次。
    from services.agent_runtime.orchestrator import NON_RETRYABLE
    assert "device_unavailable" in NON_RETRYABLE


def test_disconnect_drops_the_session_and_fails_pending_calls():
    async def scenario():
        local = DeviceRegistry()
        closed: list[str] = []

        async def send(frame: dict) -> None:
            raise AssertionError("a revoked device must not be sent new frames")

        async def close() -> None:
            closed.append("closed")

        session = DeviceSession(
            device_id="d1", tenant_id="t1", workspace="/w", platform="darwin",
            capabilities={"local_read_file"}, send=send, close=close,
        )
        local.register(session)
        future = asyncio.get_running_loop().create_future()
        session.pending["r1"] = future

        assert await local.disconnect("t1", "d1") is True
        assert closed == ["closed"]
        assert local.online_all() == []
        with pytest.raises(DeviceUnavailable):
            await future
        # 不在线的设备再吊销一次没有副作用。
        assert await local.disconnect("t1", "d1") is False
        return session

    assert asyncio.run(scenario()).pending == {}


def test_disconnect_endpoint_requires_the_internal_token(monkeypatch):
    with _client(monkeypatch) as client:
        assert client.post("/internal/devices/d1/disconnect",
                           params={"tenant_id": "t1"}).status_code == 403


def test_disconnect_endpoint_closes_an_online_device(monkeypatch):
    closed: list[str] = []

    async def send(frame: dict) -> None:
        return None

    async def close() -> None:
        closed.append("closed")

    registry.register(DeviceSession(
        device_id="d1", tenant_id="t1", workspace="/w", platform="darwin",
        capabilities={"local_read_file"}, send=send, close=close,
    ))

    with _client(monkeypatch) as client:
        response = client.post(
            "/internal/devices/d1/disconnect", params={"tenant_id": "t1"},
            headers={"X-IPX-Internal": protocol.internal_token()},
        )
        assert response.json() == {"disconnected": True}
        again = client.post(
            "/internal/devices/d1/disconnect", params={"tenant_id": "t1"},
            headers={"X-IPX-Internal": protocol.internal_token()},
        )
        assert again.json() == {"disconnected": False}

    assert closed == ["closed"]
    assert registry.online_all() == []

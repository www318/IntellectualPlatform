"""多副本在线表与跨副本转发。

不连真 Redis：presence 的契约只有 set/get/delete/scan 四个动作，用一个内存实现
就能把"登记、续期、过期、退化为单副本"这些行为定死。转发那一段用
``httpx.MockTransport`` 模拟另一个副本，验证的是路由决策而不是网络。
"""
from __future__ import annotations

import asyncio
import fnmatch
import json

import httpx
import pytest

from services.device_gateway import server
from services.device_gateway.presence import TTL_SECONDS, Presence


class _FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.expiries: list[int | None] = []
        self.fail = False

    async def set(self, key, value, ex=None):
        if self.fail:
            raise RuntimeError("redis is down")
        self.data[key] = value
        self.expiries.append(ex)

    async def get(self, key):
        if self.fail:
            raise RuntimeError("redis is down")
        return self.data.get(key)

    async def delete(self, key):
        self.data.pop(key, None)

    async def scan_iter(self, match):
        for key in list(self.data):
            if fnmatch.fnmatch(key, match):
                yield key

    async def aclose(self):
        return None


def _presence(client: _FakeRedis, advertise: str) -> Presence:
    return Presence(advertise=advertise, client=client)


def test_claim_registers_the_instance_with_a_ttl():
    async def scenario():
        redis = _FakeRedis()
        here = _presence(redis, "http://a:8110")
        await here.claim("t1", "d1", {"local_read_file"})
        return redis, here

    redis, here = asyncio.run(scenario())
    entry = json.loads(redis.data[Presence.key("t1", "d1")])
    assert entry == {"instance": "http://a:8110", "capabilities": ["local_read_file"]}
    assert redis.expiries == [TTL_SECONDS]
    assert here.enabled


def test_another_instance_can_find_the_owner_and_the_capability():
    async def scenario():
        redis = _FakeRedis()
        await _presence(redis, "http://a:8110").claim("t1", "d1", {"local_read_file"})
        elsewhere = _presence(redis, "http://b:8110")
        return (
            await elsewhere.owner("t1", "d1"),
            await elsewhere.candidates("t1", "local_read_file"),
            await elsewhere.candidates("t1", "local_list_dir"),
        )

    owner, matches, others = asyncio.run(scenario())
    assert owner == "http://a:8110"
    assert matches == [("d1", "http://a:8110")]
    assert others == []


def test_an_instance_never_forwards_to_itself():
    async def scenario():
        redis = _FakeRedis()
        here = _presence(redis, "http://a:8110")
        await here.claim("t1", "d1", {"local_read_file"})
        return await here.owner("t1", "d1"), await here.candidates("t1", "local_read_file")

    owner, candidates = asyncio.run(scenario())
    assert owner is None
    assert candidates == []


def test_release_and_tenant_scoping():
    async def scenario():
        redis = _FakeRedis()
        here = _presence(redis, "http://a:8110")
        await here.claim("t1", "d1", {"local_read_file"})
        await here.claim("t2", "d2", {"local_read_file"})
        other = _presence(redis, "http://b:8110")
        seen = await other.candidates("t1", "local_read_file")
        await here.release("t1", "d1")
        return seen, await other.candidates("t1", "local_read_file"), redis

    seen, after_release, redis = asyncio.run(scenario())
    assert seen == [("d1", "http://a:8110")]
    assert after_release == []
    assert Presence.key("t2", "d2") in redis.data


def test_redis_failures_degrade_to_single_instance():
    async def scenario():
        redis = _FakeRedis()
        redis.fail = True
        here = _presence(redis, "http://a:8110")
        await here.claim("t1", "d1", {"local_read_file"})  # 不抛
        return await here.owner("t1", "d1"), await here.candidates("t1", "local_read_file")

    assert asyncio.run(scenario()) == (None, [])


def test_presence_is_off_without_redis():
    presence = Presence()
    assert presence.enabled is False
    assert asyncio.run(presence.claim("t1", "d1", {"x"})) is None
    assert asyncio.run(presence.candidates("t1", "x")) == []


class _FakePresence:
    enabled = True
    advertise = "http://self:8110"

    def __init__(self, candidates: list[tuple[str, str]], owner: str | None = None) -> None:
        self._candidates = candidates
        self._owner = owner

    async def candidates(self, tenant_id: str, tool_name: str):
        return self._candidates

    async def entries(self, tenant_id: str):
        return [{"device_id": "d9", "instance": "http://other:8110",
                 "capabilities": ["local_read_file"]}]

    async def owner(self, tenant_id: str, device_id: str):
        return self._owner

    async def claim(self, *args, **kwargs):
        return None

    async def release(self, *args, **kwargs):
        return None

    async def keep_alive(self, *args, **kwargs):
        return None


def _client_factory(monkeypatch, handler, calls: list):
    real = httpx.AsyncClient

    def factory(**kwargs):
        calls.append(kwargs.get("timeout"))
        return real(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def test_invoke_forwards_to_the_replica_holding_the_device(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "presence-test-secret-32-bytes-long")
    monkeypatch.setattr(server, "presence", _FakePresence([("d1", "http://other:8110")]))
    audited: list = []
    monkeypatch.setattr(server, "_record_request", lambda *args, **kwargs: audited.append(args))

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/forward"
        assert json.loads(request.content)["tool"] == "local_read_file"
        return httpx.Response(200, json={"result": {"content": "from the other replica"},
                                         "device_id": "d1"})

    calls: list = []
    _client_factory(monkeypatch, handler, calls)

    with TestClient(server.app) as client:
        response = client.post(
            "/internal/invoke",
            headers={"X-IPX-Internal": server.protocol.internal_token()},
            json={"tenant_id": "t1", "tool": "local_read_file",
                  "arguments": {"path": "a.md"}, "timeout_ms": 2000},
        )

    assert response.status_code == 200
    assert response.json()["device_id"] == "d1"
    # 转发出去的那次调用由持有设备的副本落审计，本副本不能再写一行。
    assert audited == []


def test_a_failed_forward_falls_back_to_offline_with_an_audit_row(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "presence-test-secret-32-bytes-long")
    monkeypatch.setattr(server, "presence", _FakePresence([("d1", "http://other:8110")]))
    audited: list = []
    monkeypatch.setattr(server, "_record_request", lambda *args, **kwargs: audited.append(args))

    _client_factory(monkeypatch, lambda request: httpx.Response(503), [])

    with TestClient(server.app) as client:
        response = client.post(
            "/internal/invoke",
            headers={"X-IPX-Internal": server.protocol.internal_token()},
            json={"tenant_id": "t1", "tool": "local_read_file", "arguments": {},
                  "timeout_ms": 2000},
        )

    assert response.status_code == 404
    assert audited and audited[0][3] == "offline"


def test_the_device_list_includes_devices_on_other_replicas(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", "presence-test-secret-32-bytes-long")
    monkeypatch.setattr(server, "presence", _FakePresence([]))

    with TestClient(server.app) as client:
        body = client.get(
            "/internal/devices", params={"tenant_id": "t1"},
            headers={"X-IPX-Internal": server.protocol.internal_token()},
        ).json()

    assert [item["device_id"] for item in body["devices"]] == ["d9"]
    assert body["devices"][0]["instance"] == "http://other:8110"

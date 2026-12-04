"""A2A 协议基线与受控发现：Card 校验、变更哈希、SSRF 与响应上限。"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from services.a2a import discovery, protocol
from services.web_search import security


def fake_dns(monkeypatch, address: str = "93.184.216.34"):
    monkeypatch.setattr(
        security.socket, "getaddrinfo",
        lambda host, port, *a, **k: [(2, 1, 6, "", (address, 0))],
    )


def card(**overrides) -> dict:
    value = {
        "name": "Partner Research Agent",
        "description": "External research agent",
        "version": "1.2.0",
        "supportedInterfaces": [
            {"url": "https://partner.example/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
        ],
        "capabilities": {"streaming": True, "pushNotifications": False},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain", "application/json"],
        "skills": [
            {
                "id": "enterprise-research",
                "name": "Enterprise Research",
                "description": "Research enterprise technologies",
                "tags": ["research", "analysis"],
            }
        ],
    }
    value.update(overrides)
    return value


def test_valid_card_parses_into_official_protocol_object():
    parsed = protocol.card_from_dict(card())
    assert parsed.name == "Partner Research Agent"
    assert parsed.supported_interfaces[0].protocol_binding == "JSONRPC"
    assert [skill.id for skill in parsed.skills] == ["enterprise-research"]


def test_card_hash_is_stable_and_tracks_content_changes():
    first = protocol.card_hash(protocol.card_to_dict(protocol.card_from_dict(card())))
    again = protocol.card_hash(protocol.card_to_dict(protocol.card_from_dict(card())))
    changed = protocol.card_hash(
        protocol.card_to_dict(protocol.card_from_dict(card(version="1.3.0")))
    )
    assert first == again
    assert first != changed


@pytest.mark.parametrize("overrides, reason", [
    ({"supportedInterfaces": []}, "supported_interfaces"),
    ({"supportedInterfaces": [{"url": "http://partner.example/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}]}, "https 绝对地址"),
    ({"supportedInterfaces": [{"url": "https://partner.example/a2a", "protocolBinding": "SOAP", "protocolVersion": "1.0"}]}, "未知的 protocolBinding"),
    ({"supportedInterfaces": [{"url": "https://partner.example/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "0.3"}]}, "与基线 1.0 不兼容"),
    ({"skills": [
        {"id": "a", "name": "A", "description": "first", "tags": ["x"]},
        {"id": "a", "name": "B", "description": "second", "tags": ["y"]},
    ]}, "技能 id 重复"),
])
def test_invalid_cards_are_rejected(overrides, reason):
    with pytest.raises(protocol.InvalidAgentCard) as failure:
        protocol.card_from_dict(card(**overrides))
    assert reason in str(failure.value)


def test_card_referencing_undeclared_security_scheme_is_rejected():
    with pytest.raises(protocol.InvalidAgentCard) as failure:
        protocol.card_from_dict(card(securityRequirements=[{"schemes": {"oauth": []}}]))
    assert "未声明的方案" in str(failure.value)


def test_card_url_appends_well_known_path_once():
    assert discovery.card_url("https://partner.example") == (
        "https://partner.example/.well-known/agent-card.json"
    )
    already = "https://partner.example/.well-known/agent-card.json"
    assert discovery.card_url(already) == already


@pytest.mark.parametrize("url", [
    "http://partner.example/.well-known/agent-card.json",
    "https://127.0.0.1/.well-known/agent-card.json",
    "https://169.254.169.254/.well-known/agent-card.json",
    "https://10.0.0.5/.well-known/agent-card.json",
    "https://user:secret@partner.example/.well-known/agent-card.json",
    "https://partner.example:8443/.well-known/agent-card.json",
])
def test_discovery_refuses_unsafe_addresses(url):
    with pytest.raises(discovery.DiscoveryError):
        asyncio.run(discovery.fetch_agent_card(url))


def test_discovery_reads_card_from_public_endpoint(monkeypatch):
    fake_dns(monkeypatch)
    payload = card()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
    data = asyncio.run(
        discovery.fetch_agent_card(
            "https://partner.example/.well-known/agent-card.json", transport=transport
        )
    )
    assert data["name"] == payload["name"]


def test_discovery_revalidates_every_redirect_hop(monkeypatch):
    fake_dns(monkeypatch)
    hops = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        hops["count"] += 1
        if hops["count"] == 1:
            return httpx.Response(302, headers={"location": "https://127.0.0.1/card.json"})
        raise AssertionError("内网重定向目标不应被请求")

    with pytest.raises(discovery.DiscoveryError) as failure:
        asyncio.run(discovery.fetch_agent_card(
            "https://partner.example/.well-known/agent-card.json",
            transport=httpx.MockTransport(handler),
        ))
    assert "重定向目标不安全" in str(failure.value)


def test_discovery_rejects_oversized_and_non_json_bodies(monkeypatch):
    fake_dns(monkeypatch)
    url = "https://partner.example/.well-known/agent-card.json"

    oversized = httpx.MockTransport(
        lambda _: httpx.Response(200, content=b"{}" + b" " * 4096,
                                 headers={"content-type": "application/json"})
    )
    with pytest.raises(discovery.DiscoveryError) as failure:
        asyncio.run(discovery.fetch_agent_card(url, max_bytes=1024, transport=oversized))
    assert "字节上限" in str(failure.value)

    wrong_type = httpx.MockTransport(
        lambda _: httpx.Response(200, content=b"<html></html>", headers={"content-type": "text/html"})
    )
    with pytest.raises(discovery.DiscoveryError) as failure:
        asyncio.run(discovery.fetch_agent_card(url, transport=wrong_type))
    assert "内容类型" in str(failure.value)

    broken = httpx.MockTransport(
        lambda _: httpx.Response(200, content=b"not json", headers={"content-type": "application/json"})
    )
    with pytest.raises(discovery.DiscoveryError) as failure:
        asyncio.run(discovery.fetch_agent_card(url, transport=broken))
    assert "不是合法 JSON" in str(failure.value)


def test_discovery_rejects_json_that_is_not_an_object(monkeypatch):
    fake_dns(monkeypatch)
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, content=json.dumps([1, 2]), headers={"content-type": "application/json"})
    )
    with pytest.raises(discovery.DiscoveryError) as failure:
        asyncio.run(discovery.fetch_agent_card(
            "https://partner.example/.well-known/agent-card.json", transport=transport
        ))
    assert "必须是 JSON 对象" in str(failure.value)

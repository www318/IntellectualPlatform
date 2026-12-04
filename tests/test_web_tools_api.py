"""Web 工具注册与开关：定义常驻、未启用时对规划隐藏是两件事。"""
from __future__ import annotations


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_web_tools_are_registered_but_gated(monkeypatch):
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app
    from services.web_search.config import web_search_enabled

    monkeypatch.delenv("IPX_WEB_SEARCH_ENABLED", raising=False)
    assert web_search_enabled() is False

    account = register_account("Web Tools Tenant")
    with TestClient(app) as client:
        builtin = client.get("/api/agent/tools", headers=_headers(account))
        assert builtin.status_code == 200
        tools = builtin.json()["tools"]
        names = {tool["name"] for tool in tools}
        assert {"web_search", "web_fetch", "web_research"} <= names
        browser_names = {
            "web_browser_fetch", "web_browser_extract",
            "web_browser_navigate", "web_browser_interact",
        }
        assert browser_names <= names
        interact = next(tool for tool in tools if tool["name"] == "web_browser_interact")
        assert interact["annotations"]["readOnlyHint"] is False

        agents = client.get("/api/agents", headers=_headers(account)).json()
        assistant = next(agent for agent in agents if agent["name"] == "Knowledge Assistant")
        bindings = client.get(f"/api/agents/{assistant['id']}/tools", headers=_headers(account))
        assert bindings.status_code == 200
        bound = {item["name"] for item in bindings.json()}
        assert {"web_search", "web_fetch", "web_research"} <= bound
        assert browser_names <= bound

    # 开关只影响运行时可见性；定义与绑定保留，便于开启后立即生效。
    monkeypatch.setenv("IPX_WEB_SEARCH_ENABLED", "true")
    assert web_search_enabled() is True

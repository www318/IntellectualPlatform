"""Browser Runtime 集成：Agent 工具、Web Connector、会话隔离、robots 与风险分类。"""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

import services.browser_runtime.security as browser_security
import services.browser_runtime.session as browser_session
import services.web_search.security as web_security
from packages.connector_hub.base import InMemoryStateStore
from packages.connector_hub.connectors.web.connector import WebConnector
from packages.connector_hub.models import ChangeType
from services.agent_runtime.tools.browser import runtime as browser_tool_runtime
from services.agent_runtime.tools.browser.run_tool import run_tool
from services.browser_runtime.actions import classify_action
from services.browser_runtime.config import BrowserRuntimeConfig
from services.browser_runtime.schemas import BrowserFetchRequest, BrowserFetchResult
from services.browser_runtime.security import RobotsPolicy, validate_fetch_url
from services.browser_runtime.session import SessionManager, TenantIsolationError
from services.connector_hub.sinks import _merge_metadata


def fake_public_dns(monkeypatch, address: str = "93.184.216.34") -> None:
    monkeypatch.setattr(
        web_security.socket, "getaddrinfo",
        lambda host, port, *args, **kwargs: [(2, 1, 6, "", (address, 0))],
    )


class FakeBrowserManager:
    def __init__(self) -> None:
        self.actions: list[tuple] = []

    async def fetch(self, request: BrowserFetchRequest) -> BrowserFetchResult:
        return BrowserFetchResult.build(
            url=request.url,
            content="# Title\n\nBody",
            content_type="text/markdown",
            extraction_method="moli.markdown",
            browser_version="moli 1.1.30",
            title="Title",
        )

    async def execute_action(
        self, session_id: str, action: dict, tenant_id: str | None = None,
    ) -> dict:
        self.actions.append((session_id, tuple(sorted(action.items())), tenant_id))
        return {"status": "completed", "session_id": session_id, "action": action.get("type")}


def test_browser_tools_dispatch_and_block_sensitive_actions():
    fake = FakeBrowserManager()
    browser_tool_runtime.set_browser_manager(fake)
    try:
        fetched = asyncio.run(run_tool("web_browser_fetch", {"url": "https://example.com"}))
        assert fetched["title"] == "Title"
        assert fetched["content_hash"]

        extracted = asyncio.run(run_tool("web_browser_extract", {"content": "# Doc\n\nText"}))
        assert extracted["title"] == "Doc"

        asyncio.run(run_tool(
            "web_browser_interact",
            {"session_id": "s-1", "action": {"type": "click", "selector": "button"}},
            tenant_id="tenant-1",
        ))
        assert fake.actions[-1][2] == "tenant-1"

        with pytest.raises(PermissionError):
            asyncio.run(run_tool(
                "web_browser_interact",
                {
                    "session_id": "s-1",
                    "action": {"type": "fill", "selector": "input[name=password]"},
                },
                tenant_id="tenant-1",
            ))
    finally:
        browser_tool_runtime.reset_browser_manager()


class FakeFetcher:
    def __init__(self) -> None:
        self.text = "# Title\n\nBody"
        self.calls: list[str] = []

    async def fetch(self, request: BrowserFetchRequest) -> BrowserFetchResult:
        self.calls.append(request.url)
        return BrowserFetchResult.build(
            url=request.url,
            content=self.text,
            content_type="text/markdown",
            extraction_method="moli.markdown",
            browser_version="moli 1.1.30",
            title="Title",
        )


class RecordingSink:
    def __init__(self) -> None:
        self.applied: list = []
        self.deleted: list = []

    def apply(self, change) -> None:
        self.applied.append(change)

    def delete(self, change) -> None:
        self.deleted.append(change)


def test_web_connector_versions_only_changed_content(monkeypatch):
    from packages.connector_hub.engine import SyncEngine

    fake_public_dns(monkeypatch)
    fetcher = FakeFetcher()
    connector = WebConnector({"urls": ["https://example.com/docs"]}, fetcher=fetcher)
    connector.validate()
    store = InMemoryStateStore()
    sink = RecordingSink()

    first = SyncEngine(connector, store, sink).run("ds-1")
    assert first.added == 1
    assert len(sink.applied) == 1
    assert sink.applied[0].type == ChangeType.ADDED
    assert sink.applied[0].resource.metadata["source_url"] == "https://example.com/docs"
    assert sink.applied[0].resource.metadata["extractor"] == "moli"

    second = SyncEngine(connector, store, sink).run("ds-1")
    assert second.skipped == 1
    assert len(sink.applied) == 1

    fetcher.text = "# Title\n\nBody changed"
    third = SyncEngine(connector, store, sink).run("ds-1")
    assert third.modified == 1
    assert len(sink.applied) == 2
    assert sink.applied[-1].previous_checksum == sink.applied[0].checksum


def test_metadata_merge_preserves_existing_fields():
    merged = _merge_metadata('{"title":"old","source":{"type":"url"}}', {"title": "new"})
    assert merged == '{"title": "new", "source": {"type": "url"}}'


def test_robots_policy_blocks_disallowed_paths(monkeypatch):
    fake_public_dns(monkeypatch)

    class FakeResponse:
        status_code = 200
        is_redirect = False
        text = "User-agent: *\nDisallow: /private\n"

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url):
            return FakeResponse()

    monkeypatch.setattr(browser_security.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    policy = RobotsPolicy(user_agent="IPX-BrowserRuntime/1.0")
    assert asyncio.run(policy.allowed("https://example.com/public")) is True
    assert asyncio.run(policy.allowed("https://example.com/private/x")) is False


def test_domain_allowlist_rejects_other_hosts(monkeypatch):
    fake_public_dns(monkeypatch)
    with pytest.raises(browser_security.UnsafeURLError):
        validate_fetch_url(
            "https://other.example.net/", allowed_hosts=("docs.example.com",),
        )
    assert validate_fetch_url(
        "https://docs.example.com/a", allowed_hosts=("example.com",),
    )


def test_sessions_are_tenant_isolated(monkeypatch, tmp_path):
    class FakeProcess:
        pid = 987654
        returncode = None

        async def wait(self):
            self.returncode = 0
            return 0

    async def fake_exec(*args, **kwargs):
        return FakeProcess()

    monkeypatch.setattr(browser_session.asyncio, "create_subprocess_exec", fake_exec)

    async def fake_wait(self, port):
        return None

    monkeypatch.setattr(SessionManager, "_wait_for_port", fake_wait)
    config = replace(
        BrowserRuntimeConfig.from_env(),
        serve_enabled=True,
        profile_root=str(tmp_path),
        tenant_budget_per_minute=100,
    )
    manager = SessionManager(config)

    async def scenario():
        first = await manager.create("tenant-a", profile_id="profile-1")
        second = await manager.create("tenant-b", profile_id="profile-1")
        assert first.profile_dir != second.profile_dir
        assert first.port != second.port
        with pytest.raises(TenantIsolationError):
            await manager.get(first.session_id, "tenant-b")
        await manager.close(first.session_id)
        assert manager.active_count("tenant-a") == 0

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("action", "risk"),
    [
        ({"type": "click", "selector": "button"}, "HIGH"),
        ({"type": "screenshot"}, "LOW"),
        ({"type": "fill", "selector": "#card_number"}, "CRITICAL"),
        ({"type": "submit"}, "CRITICAL"),
    ],
)
def test_action_risk_classification(action, risk):
    assert classify_action(action) == risk

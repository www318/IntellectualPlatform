"""Browser Runtime：CLI 封装、SSRF、超时/输出上限与统一结果结构。"""
from __future__ import annotations

import asyncio
import hashlib

import pytest

import services.browser_runtime.moli_client as moli_client
import services.web_search.security as web_security
from services.browser_runtime.manager import (
    BrowserManager,
    BrowserRuntimeDisabled,
    StatefulBrowserUnavailable,
)
from services.browser_runtime.moli_client import (
    MoliClient,
    MoliCommandError,
    MoliOutputTooLargeError,
    MoliTimeoutError,
    MoliUnavailableError,
)
from services.browser_runtime.schemas import BrowserFetchRequest
from services.web_search.security import UnsafeURLError


class FakeStream:
    def __init__(self, data: bytes = b"") -> None:
        self.data = data

    async def read(self, size: int = -1) -> bytes:
        if not self.data:
            return b""
        chunk = self.data[:size] if size > 0 else self.data
        self.data = self.data[size:] if size > 0 else b""
        return chunk


class FakeProcess:
    pid = 424242

    def __init__(self, stdout: bytes = b"", stderr: bytes = b"", return_code: int = 0) -> None:
        self.stdout = FakeStream(stdout)
        self.stderr = FakeStream(stderr)
        self.returncode: int | None = None
        self._return_code = return_code

    async def wait(self) -> int:
        if self.returncode is None:
            self.returncode = self._return_code
        return self.returncode


def install_fake_moli(monkeypatch, *, stdout: bytes = b"# Title\n\nBody", stderr: bytes = b"",
                      return_code: int = 0, calls: list | None = None) -> None:
    async def fake_exec(*args, **kwargs):
        if calls is not None:
            calls.append(args)
        if "--version" in args:
            return FakeProcess(stdout=b"moli 1.1.30\n")
        return FakeProcess(stdout=stdout, stderr=stderr, return_code=return_code)

    monkeypatch.setattr(moli_client.asyncio, "create_subprocess_exec", fake_exec)


def fake_public_dns(monkeypatch, address: str = "93.184.216.34") -> None:
    monkeypatch.setattr(
        web_security.socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [(2, 1, 6, "", (address, 0))],
    )


def test_client_builds_expected_cli_and_returns_result(monkeypatch):
    calls: list = []
    install_fake_moli(monkeypatch, calls=calls)
    result = asyncio.run(MoliClient().fetch("https://example.com", wait_selector="body"))

    assert calls[0] == (
        "moli", "fetch", "--dump", "markdown", "--wait", "done",
        "--wait-selector", "body", "https://example.com",
    )
    assert result.content == "# Title\n\nBody"
    assert result.return_code == 0
    assert result.format == "markdown"


def test_manager_fetch_builds_browser_result(monkeypatch):
    monkeypatch.setenv("IPX_BROWSER_RUNTIME_ENABLED", "true")
    fake_public_dns(monkeypatch)
    install_fake_moli(monkeypatch, stdout=b"# Title\n\nBody")
    manager = BrowserManager()

    result = asyncio.run(manager.fetch("https://example.com/docs"))
    payload = result.to_dict()

    assert result.title == "Title"
    assert result.content_hash == hashlib.sha256(b"# Title\n\nBody").hexdigest()
    assert result.browser_version == "moli 1.1.30"
    assert result.extraction_method == "moli.markdown"
    assert result.final_url == result.requested_url
    assert result.status_code is None
    assert payload["content_type"] == "text/markdown"
    assert payload["fetched_at"].endswith("+00:00")


def test_fetch_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("IPX_BROWSER_RUNTIME_ENABLED", raising=False)
    with pytest.raises(BrowserRuntimeDisabled):
        asyncio.run(BrowserManager().fetch("https://example.com"))


def test_ssrf_blocks_literal_and_resolved_private_hosts(monkeypatch):
    monkeypatch.setenv("IPX_BROWSER_RUNTIME_ENABLED", "true")
    manager = BrowserManager()

    with pytest.raises(UnsafeURLError):
        asyncio.run(manager.fetch("http://127.0.0.1:8080"))

    fake_public_dns(monkeypatch, address="10.0.0.8")
    with pytest.raises(UnsafeURLError):
        asyncio.run(manager.fetch("https://example.com"))


def test_timeout_terminates_process(monkeypatch):
    class SlowStream:
        async def read(self, size: int = -1) -> bytes:
            await asyncio.sleep(0.05)
            return b"x"

    async def slow_exec(*args, **kwargs):
        process = FakeProcess()
        process.stdout = SlowStream()
        return process

    monkeypatch.setattr(moli_client.asyncio, "create_subprocess_exec", slow_exec)
    with pytest.raises(MoliTimeoutError):
        asyncio.run(MoliClient(timeout=0.01).fetch("https://example.com"))


def test_output_limit_terminates_process(monkeypatch):
    install_fake_moli(monkeypatch, stdout=b"x" * 100)
    with pytest.raises(MoliOutputTooLargeError):
        asyncio.run(MoliClient(max_output_bytes=16).fetch("https://example.com"))


def test_command_error_includes_stderr(monkeypatch):
    install_fake_moli(monkeypatch, return_code=3, stderr=b"bad url")
    with pytest.raises(MoliCommandError, match="bad url"):
        asyncio.run(MoliClient().fetch("https://example.com"))


def test_missing_binary_is_explicit(monkeypatch):
    async def missing_exec(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(moli_client.asyncio, "create_subprocess_exec", missing_exec)
    with pytest.raises(MoliUnavailableError):
        asyncio.run(MoliClient().fetch("https://example.com"))


def test_stateful_browser_is_explicitly_unavailable(monkeypatch):
    monkeypatch.delenv("IPX_BROWSER_RUNTIME_SERVE_ENABLED", raising=False)
    manager = BrowserManager()
    with pytest.raises(ValueError):
        asyncio.run(manager.create_session({}))
    with pytest.raises(StatefulBrowserUnavailable):
        asyncio.run(manager.create_session({"tenant_id": "tenant-1"}))


def test_request_validates_format_and_url():
    with pytest.raises(ValueError):
        BrowserFetchRequest(url="")
    with pytest.raises(ValueError):
        BrowserFetchRequest(url="https://example.com", format="pdf")

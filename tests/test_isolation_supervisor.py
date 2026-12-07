"""HARNESS-02: execution isolation, Sandbox Supervisor and capability wiring.

The security property under test is honesty: no provider means no isolation,
a partially implemented provider is not "ready", and verified isolation flags
come only from a supervisor probe. The supervisor must still own the process
lifecycle so message-only external Harnesses keep working in an explicit
``unmanaged`` mode.
"""
from __future__ import annotations

import asyncio
import os
import sys

import pytest

from services.agent_runtime import external, harness_capabilities
from services.agent_runtime.harness_capabilities import (
    DeclaredCapabilities,
    RunHarnessAuthorization,
    TenantHarnessPolicy,
    resolve_effective_capabilities,
)
from services.agent_runtime.isolation import (
    ISOLATION_PROVIDER_ENV,
    REQUIRE_ISOLATION_ENV,
    IsolationLimits,
    IsolationProbe,
    SandboxHandle,
    SandboxSupervisor,
    UnsupportedIsolationProvider,
    probe_isolation,
    select_isolation_provider,
)

_EXTERNAL_CONFIG = {"command": [sys.executable, "-c", "pass"], "protocol": "ipx-jsonl"}
_ALLOW_POLICY = TenantHarnessPolicy(allow_tool_proxy=True, allow_approval_wait=True)
_ALLOW_RUN = RunHarnessAuthorization(allow_tool_proxy=True)


class _FakeProcess:
    pid = 4242
    returncode = None


class _StaticProvider:
    name = "static"

    def __init__(self, probe: IsolationProbe):
        self._probe = probe

    def probe(self) -> IsolationProbe:
        return self._probe


class _BrokenProvider(UnsupportedIsolationProvider):
    name = "broken"

    def probe(self) -> IsolationProbe:
        raise RuntimeError("probe exploded")


class _RecordingProvider:
    """Full provider lifecycle double; records ordering and arguments."""

    name = "fake"

    def __init__(self, probe: IsolationProbe | None = None, *, fail_spawn: bool = False):
        self.probe_result = probe or IsolationProbe(
            provider="fake",
            supported=True,
            filesystem=True,
            network=True,
            process=True,
            credentials=True,
            resource_limits=True,
            source="server:isolation:fake",
        )
        self.fail_spawn = fail_spawn
        self.calls: list[str] = []
        self.spec = None
        self.prepared = None
        self.spawn_args = None
        self.terminated = 0
        self.cleaned = 0

    def probe(self) -> IsolationProbe:
        return self.probe_result

    async def prepare(self, spec):
        self.calls.append("prepare")
        self.spec = spec
        self.prepared = {"token": "prepared"}
        return self.prepared

    async def spawn(self, prepared, command, *, stdin, stdout, stderr, limit):
        self.calls.append("spawn")
        self.spawn_args = (prepared, list(command), limit)
        if self.fail_spawn:
            raise OSError("spawn failed")
        return _FakeProcess()

    async def inspect(self, handle):
        self.calls.append("inspect")
        return {"provider": "fake", "mode": "isolated", "isolated": True, "pid": handle.process.pid}

    async def terminate(self, handle):
        self.calls.append("terminate")
        self.terminated += 1

    async def cleanup(self, handle):
        self.calls.append("cleanup")
        self.cleaned += 1


# ---------------------------------------------------------------------------
# 1-4: the default provider is honest and fail-closed


def test_unsupported_provider_reports_no_isolation():
    probe = UnsupportedIsolationProvider().probe()
    assert probe.supported is False
    assert probe.ready is False
    assert not any((
        probe.filesystem, probe.network, probe.process,
        probe.credentials, probe.resource_limits,
    ))
    assert probe.reason


def test_unknown_provider_selection_fails_closed(monkeypatch):
    monkeypatch.setenv(ISOLATION_PROVIDER_ENV, "firejail")
    provider = select_isolation_provider()
    assert provider.name == "unsupported"
    probe = probe_isolation(provider)
    assert probe.supported is False
    assert probe.ready is False
    assert "firejail" in probe.reason


def test_probe_failure_is_reported_as_unsupported():
    probe = probe_isolation(_BrokenProvider())
    assert probe.supported is False
    assert probe.ready is False
    assert "probe exploded" in probe.reason


def test_partial_provider_is_not_ready():
    partial = IsolationProbe(
        provider="fake", supported=True,
        filesystem=True, network=False, process=True,
        credentials=True, resource_limits=True,
    )
    probe = probe_isolation(_StaticProvider(partial))
    assert probe.supported is False
    assert probe.ready is False
    assert "网络" in probe.reason


# ---------------------------------------------------------------------------
# 5-7: verified isolation comes only from the probe


def test_verified_isolation_is_driven_by_probe(monkeypatch):
    full = IsolationProbe(
        provider="fake", supported=True,
        filesystem=True, network=True, process=True,
        credentials=True, resource_limits=True,
        source="server:isolation:fake",
    )
    monkeypatch.setattr(harness_capabilities, "probe_isolation", lambda: full)

    verified = harness_capabilities.verify_capabilities("external", _EXTERNAL_CONFIG)
    assert verified.verification_status == "verified"
    assert verified.isolation_ready is True
    assert verified.verification_source == "server:isolation:fake"
    assert verified.failure_reason == ""
    # Real isolation still does not authorize the tool proxy (HARNESS-05).
    declared = DeclaredCapabilities(
        streaming=True, tools=True,
        tool_request_proxy=True,
        tool_proxy_protocols=("ipx-tool-proxy-v1",),
        approval_wait=True,
    )
    effective = resolve_effective_capabilities(
        kind="external", declared=declared, verified=verified,
        tenant_policy=_ALLOW_POLICY, run_authorization=_ALLOW_RUN,
    )
    assert effective.controlled_tool_execution is False
    assert effective.approval_wait is False


def test_partial_isolation_never_unlocks_the_proxy(monkeypatch):
    partial = IsolationProbe(
        provider="fake", supported=True,
        filesystem=True, network=True, process=True,
        credentials=True, resource_limits=False,
    )
    monkeypatch.setattr(harness_capabilities, "probe_isolation", lambda: partial)

    verified = harness_capabilities.verify_capabilities("external", _EXTERNAL_CONFIG)
    assert verified.isolation_ready is False
    assert verified.filesystem_isolation is False
    assert verified.verification_status == "unsupported"

    declared = DeclaredCapabilities(
        streaming=True, tools=True,
        tool_request_proxy=True,
        tool_proxy_protocols=("ipx-tool-proxy-v1",),
        approval_wait=True,
    )
    effective = resolve_effective_capabilities(
        kind="external", declared=declared, verified=verified,
        tenant_policy=_ALLOW_POLICY, run_authorization=_ALLOW_RUN,
    )
    assert effective.controlled_tool_execution is False
    assert effective.tool_proxy_disabled_reason


def test_default_deployment_stays_unsupported(monkeypatch):
    from services.agent_runtime.isolation import IsolationProbe

    monkeypatch.setattr(
        harness_capabilities, "probe_isolation",
        lambda: IsolationProbe(provider="unsupported", reason="test: isolation disabled"),
    )
    verified = harness_capabilities.verify_capabilities("external", _EXTERNAL_CONFIG)
    assert verified.verification_status == "unsupported"
    assert verified.isolation_ready is False
    assert verified.tool_request_proxy is False


# ---------------------------------------------------------------------------
# 8-10: supervisor lifecycle


def test_supervisor_runs_the_full_provider_lifecycle():
    provider = _RecordingProvider()

    async def scenario():
        supervisor = SandboxSupervisor(
            workspace_dir="/workspace", env={"PATH": "/bin"}, provider=provider,
        )
        assert supervisor.isolated is True
        assert supervisor.mode == "isolated"

        handle = await supervisor.spawn(["python3", "-c", "pass"], limit=1234)
        assert isinstance(handle, SandboxHandle)
        assert handle.isolated is True and handle.mode == "isolated"
        assert provider.calls[:2] == ["prepare", "spawn"]
        assert provider.spec.workspace_dir == "/workspace"
        assert provider.spec.env == {"PATH": "/bin"}
        assert provider.spec.limits == IsolationLimits()
        assert provider.spawn_args == ({"token": "prepared"}, ["python3", "-c", "pass"], 1234)

        status = await supervisor.inspect(handle)
        assert status["isolated"] is True

        await supervisor.terminate(handle)
        await supervisor.cleanup(handle)
        await supervisor.cleanup(handle)
        assert provider.terminated == 1
        assert provider.cleaned == 1

    asyncio.run(scenario())


def test_supervisor_reports_unmanaged_mode_honestly():
    supervisor = SandboxSupervisor(
        workspace_dir="/workspace", env={}, provider=UnsupportedIsolationProvider(),
    )
    status = supervisor.status()
    assert status["mode"] == "unmanaged"
    assert status["isolated"] is False
    assert status["probe"]["ready"] is False
    assert status["limits"] == IsolationLimits().as_dict()


def test_spawn_failure_propagates_and_is_not_masked():
    provider = _RecordingProvider(fail_spawn=True)

    async def scenario():
        supervisor = SandboxSupervisor(workspace_dir=os.getcwd(), env={}, provider=provider)
        with pytest.raises(OSError):
            await supervisor.spawn([sys.executable, "-c", "pass"])

    asyncio.run(scenario())


def test_unmanaged_supervisor_terminates_the_process_group():
    async def scenario():
        supervisor = SandboxSupervisor(
            workspace_dir=os.getcwd(),
            env={"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")},
            provider=UnsupportedIsolationProvider(),
        )
        handle = await supervisor.spawn(
            [sys.executable, "-c", "import time; time.sleep(30)"],
        )
        assert handle.mode == "unmanaged"
        assert handle.isolated is False

        status = await supervisor.inspect(handle)
        assert status["mode"] == "unmanaged"
        assert status["isolated"] is False
        assert status["pid"] == handle.process.pid

        await supervisor.terminate(handle)
        assert handle.process.returncode is not None
        await supervisor.cleanup(handle)

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 11: the external harness spawn path goes through the supervisor


def test_external_harness_spawns_through_the_supervisor(tmp_path, monkeypatch):
    spawned: list[list[str]] = []
    original = external.SandboxSupervisor.spawn

    async def recording_spawn(self, command, **kwargs):
        spawned.append(list(command))
        return await original(self, command, **kwargs)

    monkeypatch.setattr(external.SandboxSupervisor, "spawn", recording_spawn)
    script = tmp_path / "harness.py"
    script.write_text(
        "import json, sys\n"
        "sys.stdin.readline()\n"
        "print(json.dumps({'type': 'final', 'answer': 'ok'}), flush=True)\n",
        encoding="utf-8",
    )
    events: list[dict] = []

    async def emit(payload: dict) -> None:
        events.append(payload)

    result = asyncio.run(external.run_external_harness(
        config={
            "command": [sys.executable, str(script)],
            "protocol": "ipx-jsonl",
            "timeout_seconds": 10,
        },
        workspace_dir=str(tmp_path),
        question="q",
        run_id="run-1",
        tenant_id="tenant-1",
        agent_id="agent-1",
        permission_mode="read-only",
        emit=emit,
    ))
    assert result.answer == "ok"
    assert spawned == [[sys.executable, str(script)]]


# ---------------------------------------------------------------------------
# 12-16: HARNESS-03 fail-closed policy and output limits


def _harness_script(tmp_path, body: str) -> list[str]:
    script = tmp_path / "harness.py"
    script.write_text(body, encoding="utf-8")
    return [sys.executable, str(script)]


def _run_external(config: dict, workspace: str, tmp_path) -> list[dict]:
    events: list[dict] = []

    async def emit(payload: dict) -> None:
        events.append(payload)

    asyncio.run(external.run_external_harness(
        config=config,
        workspace_dir=workspace,
        question="q",
        run_id="run-1",
        tenant_id="tenant-1",
        agent_id="agent-1",
        permission_mode="read-only",
        emit=emit,
    ))
    return events


def test_required_isolation_refuses_unmanaged_start(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "services.agent_runtime.isolation.select_isolation_provider",
        lambda: UnsupportedIsolationProvider(),
    )
    spawned: list[int] = []

    async def no_spawn(*args, **kwargs):
        spawned.append(1)

    monkeypatch.setattr(external.SandboxSupervisor, "spawn", no_spawn)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    with pytest.raises(external.ExternalHarnessError) as excinfo:
        _run_external(
            {
                "command": [sys.executable, "-c", "pass"],
                "protocol": "ipx-jsonl",
                "execution_isolation": "required",
            },
            str(workspace), tmp_path,
        )
    assert "隔离" in str(excinfo.value)
    assert spawned == []


def test_global_switch_forces_required_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv(REQUIRE_ISOLATION_ENV, "1")
    monkeypatch.setattr(
        "services.agent_runtime.isolation.select_isolation_provider",
        lambda: UnsupportedIsolationProvider(),
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    with pytest.raises(external.ExternalHarnessError):
        _run_external(
            {"command": [sys.executable, "-c", "pass"], "protocol": "ipx-jsonl"},
            str(workspace), tmp_path,
        )


def test_provider_start_failure_never_downgrades(tmp_path, monkeypatch):
    provider = _RecordingProvider(fail_spawn=True)
    monkeypatch.setattr(
        "services.agent_runtime.isolation.select_isolation_provider",
        lambda: provider,
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    with pytest.raises(external.ExternalHarnessError) as excinfo:
        _run_external(
            {
                "command": [sys.executable, "-c", "pass"],
                "protocol": "ipx-jsonl",
                "execution_isolation": "required",
            },
            str(workspace), tmp_path,
        )
    assert "无法启动外部 Harness" in str(excinfo.value)


def test_stdout_flood_is_terminated(tmp_path):
    command = _harness_script(tmp_path, (
        "import time\n"
        "while True:\n"
        "    print('x' * 512, flush=True)\n"
        "    time.sleep(0.001)\n"
    ))
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    with pytest.raises(external.ExternalHarnessError) as excinfo:
        _run_external(
            {
                "command": command,
                "protocol": "ipx-jsonl",
                "timeout_seconds": 10,
                "max_output_bytes": 2048,
            },
            str(workspace), tmp_path,
        )
    assert "输出超过" in str(excinfo.value)


def test_stderr_flood_is_terminated(tmp_path):
    command = _harness_script(tmp_path, (
        "import sys, time\n"
        "while True:\n"
        "    sys.stderr.write('e' * 1024)\n"
        "    sys.stderr.flush()\n"
        "    time.sleep(0.001)\n"
    ))
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    with pytest.raises(external.ExternalHarnessError) as excinfo:
        _run_external(
            {
                "command": command,
                "protocol": "ipx-jsonl",
                "timeout_seconds": 10,
                "max_output_bytes": 2048,
            },
            str(workspace), tmp_path,
        )
    assert "输出超过" in str(excinfo.value)

"""HARNESS-03: Linux bubblewrap provider — command shape and real isolation.

Unit tests pin the boundary construction (namespaces, read-only workspace, no
host secrets, no client-injected sandbox flags). Integration tests start a real
sandbox and try to break out; they are skipped off Linux or without bubblewrap,
and fail loudly when ``IPX_REQUIRE_LINUX_ISOLATION_TESTS=1`` says this
environment is supposed to provide real isolation.
"""
from __future__ import annotations

import asyncio
import os
import sys
import textwrap

import pytest

from services.agent_runtime import isolation_linux
from services.agent_runtime.isolation import (
    IsolationError,
    IsolationLimits,
    SandboxSpec,
    SandboxSupervisor,
)
from services.agent_runtime.isolation_linux import (
    LinuxBubblewrapProvider,
    PreparedSandbox,
    _command_mounts,
    _env_args,
    reset_probe_cache,
)

REQUIRE_REAL = str(
    os.environ.get("IPX_REQUIRE_LINUX_ISOLATION_TESTS", "")
).strip().lower() in {"1", "true", "yes", "on"}

PYTHON = "/usr/bin/python3" if os.path.isfile("/usr/bin/python3") else sys.executable


def _spec(tmp_path, env=None, limits=None) -> SandboxSpec:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    return SandboxSpec(
        workspace_dir=str(workspace),
        env=env or {"PATH": "/usr/local/bin:/usr/bin:/bin"},
        limits=limits or IsolationLimits(),
    )


def _prepared(tmp_path, spec: SandboxSpec) -> PreparedSandbox:
    return PreparedSandbox(
        root=str(tmp_path / "sandbox-root"),
        args=[
            "--unshare-all", "--die-with-parent", "--new-session",
            "--cap-drop", "ALL", "--clearenv",
            "--ro-bind", spec.workspace_dir, spec.workspace_dir,
            *_env_args(spec),
        ],
        spec=spec,
        shell="/bin/bash",
        bwrap="/usr/bin/bwrap",
    )


def _provider_or_skip() -> LinuxBubblewrapProvider:
    if not sys.platform.startswith("linux"):
        if REQUIRE_REAL:
            pytest.fail("IPX_REQUIRE_LINUX_ISOLATION_TESTS=1，但当前不是 Linux")
        pytest.skip("真实隔离测试只在 Linux 上运行")
    reset_probe_cache()
    provider = LinuxBubblewrapProvider()
    probe = provider.probe()
    if not probe.ready:
        if REQUIRE_REAL:
            pytest.fail(f"要求真实隔离，但 Provider 未就绪：{probe.reason}")
        pytest.skip(f"bubblewrap 不可用：{probe.reason}")
    return provider


# ---------------------------------------------------------------------------
# Command construction (no bubblewrap required)


def test_command_enables_namespaces_and_read_only_workspace(tmp_path):
    spec = _spec(tmp_path)
    provider = LinuxBubblewrapProvider(bwrap="/usr/bin/bwrap")
    argv = provider.build_command(_prepared(tmp_path, spec), [PYTHON, "-c", "pass"])

    assert argv[0] == "/usr/bin/bwrap"
    for flag in ("--unshare-all", "--die-with-parent", "--new-session", "--clearenv"):
        assert flag in argv
    assert argv[argv.index("--cap-drop") + 1] == "ALL"
    pairs = list(zip(argv, argv[1:], argv[2:]))
    assert ("--ro-bind", spec.workspace_dir, spec.workspace_dir) in pairs
    # The workspace must never be writable, and host HOME never leaks in.
    bind_targets = [argv[index + 2] for index, item in enumerate(argv) if item == "--bind"]
    assert spec.workspace_dir not in bind_targets
    assert argv[argv.index("--setenv") + 1] == "PATH"
    assert "/home/ipx" in argv


def test_environment_drops_host_secrets(tmp_path):
    spec = _spec(tmp_path, env={
        "PATH": "/usr/bin:/bin",
        "HOME": "/Users/real-user",
        "SHELL": "/bin/zsh",
        "SSH_AUTH_SOCK": "/tmp/agent.sock",
        "AWS_SECRET_ACCESS_KEY": "secret",
        "IPX_RUN_ID": "run-1",
    })
    argv = _env_args(spec)
    values = [argv[index + 2] for index, item in enumerate(argv) if item == "--setenv"]
    keys = [argv[index + 1] for index, item in enumerate(argv) if item == "--setenv"]

    assert "HOME" in keys and "SSH_AUTH_SOCK" not in keys
    assert "AWS_SECRET_ACCESS_KEY" not in keys and "SHELL" not in keys
    assert values[keys.index("HOME")] == "/home/ipx"
    assert "IPX_RUN_ID" in keys
    assert "/Users/real-user" not in values


def test_executable_under_home_is_refused(tmp_path):
    with pytest.raises(IsolationError):
        _command_mounts(["/home/someone/.local/bin/tool"], str(tmp_path))


def test_executable_under_usr_needs_no_extra_mount(tmp_path):
    assert _command_mounts(["/usr/bin/python3"], str(tmp_path)) == []


def test_script_argument_is_mounted_read_only(tmp_path):
    script = tmp_path / "runner.py"
    script.write_text("print('ok')", encoding="utf-8")
    mounts = _command_mounts(["/usr/bin/python3", str(script)], str(tmp_path / "ws"))
    assert mounts[:1] == ["--ro-bind"]
    assert len(mounts) == 3


def test_bare_command_is_resolved_inside_the_sandbox(tmp_path):
    assert _command_mounts(["npx", "--version"], str(tmp_path)) == []


def test_non_linux_probe_is_unsupported(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    probe = LinuxBubblewrapProvider().probe()
    assert probe.supported is False
    assert "Linux" in probe.reason


def test_missing_bubblewrap_is_unsupported(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    provider = LinuxBubblewrapProvider.__new__(LinuxBubblewrapProvider)
    provider.bwrap = None
    provider.shell = "/bin/bash"
    probe = provider.probe()
    assert probe.supported is False
    assert "bubblewrap" in probe.reason


def test_probe_failure_is_unsupported(tmp_path, monkeypatch):
    script = tmp_path / "fake-bwrap"
    script.write_text("#!/bin/sh\necho 'namespace unavailable' >&2\nexit 1\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setattr(sys, "platform", "linux")
    provider = LinuxBubblewrapProvider(bwrap=str(script))
    provider.shell = "/bin/bash"
    probe = provider.probe()
    assert probe.supported is False
    assert "namespace unavailable" in probe.reason


# ---------------------------------------------------------------------------
# API: clients cannot inject sandbox arguments


def test_harness_config_rejects_client_sandbox_arguments():
    from services.api.routers.harnesses import _validate_harness_config

    config = _validate_harness_config("external", {
        "command": [sys.executable, "-c", "pass"],
        "sandbox_args": ["--bind", "/", "/"],
        "bwrap_args": ["--dev-bind", "/", "/"],
        "isolation_provider": "none",
        "execution_isolation": "required",
        "max_output_bytes": 4096,
    })
    assert "sandbox_args" not in config
    assert "bwrap_args" not in config
    assert "isolation_provider" not in config
    assert config["execution_isolation"] == "required"
    assert config["max_output_bytes"] == 4096
    assert config["heartbeat_timeout_seconds"] == 60


def test_harness_config_rejects_invalid_isolation_mode():
    from fastapi import HTTPException
    from services.api.routers.harnesses import _validate_harness_config

    with pytest.raises(HTTPException):
        _validate_harness_config("external", {
            "command": [sys.executable, "-c", "pass"],
            "execution_isolation": "maybe",
        })
    with pytest.raises(HTTPException):
        _validate_harness_config("external", {
            "command": [sys.executable, "-c", "pass"],
            "max_output_bytes": 1,
        })


# ---------------------------------------------------------------------------
# Real isolation (requires Linux + bubblewrap)


async def _run(
    provider: LinuxBubblewrapProvider,
    workspace: str,
    script: str,
    *,
    limits: IsolationLimits | None = None,
    extra_env: dict[str, str] | None = None,
) -> tuple[int | None, str, str]:
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin"}
    env.update(extra_env or {})
    supervisor = SandboxSupervisor(
        workspace_dir=workspace, env=env, limits=limits, provider=provider,
    )
    handle = await supervisor.spawn([PYTHON, "-c", textwrap.dedent(script)], limit=2 * 1024 * 1024)
    try:
        stdout, stderr = await asyncio.wait_for(handle.process.communicate(), timeout=30)
    finally:
        if handle.process.returncode is None:
            await supervisor.terminate(handle)
        await supervisor.cleanup(handle)
    return handle.process.returncode, stdout.decode(), stderr.decode()


def test_real_authorized_read_and_private_temp_write(tmp_path):
    provider = _provider_or_skip()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "input.txt").write_text("hello", encoding="utf-8")

    code, out, _ = asyncio.run(_run(provider, str(workspace), """
        import json, os
        payload = {
            "input": open("input.txt").read(),
            "home": os.environ.get("HOME"),
        }
        with open("/tmp/private.txt", "w") as handle:
            handle.write("ok")
        payload["tmp"] = open("/tmp/private.txt").read()
        print(json.dumps(payload))
    """))
    assert code == 0
    assert '"input": "hello"' in out
    assert '"/home/ipx"' in out
    assert '"tmp": "ok"' in out


def test_real_filesystem_boundary(tmp_path):
    provider = _provider_or_skip()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "input.txt").write_text("hello", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("host-only", encoding="utf-8")
    (workspace / "escape").symlink_to(outside)
    host_home_files = [
        os.path.join(os.path.expanduser("~"), name)
        for name in (".bashrc", ".profile", ".ssh")
    ]

    code, out, _ = asyncio.run(_run(provider, str(workspace), """
        import json, os
        result = {}
        try:
            open("input.txt", "w").write("x")
            result["workspace_write"] = True
        except OSError:
            result["workspace_write"] = False
        result["host_marker"] = os.path.exists(%r)
        result["host_home"] = any(os.path.exists(path) for path in %r)
        try:
            open("escape").read()
            result["symlink_escape"] = True
        except OSError:
            result["symlink_escape"] = False
        try:
            open("/etc/shadow").read()
            result["shadow"] = True
        except OSError:
            result["shadow"] = False
        print(json.dumps(result))
    """ % (str(outside), host_home_files)))
    assert code == 0
    assert '"workspace_write": false' in out
    assert '"host_marker": false' in out
    assert '"host_home": false' in out
    assert '"symlink_escape": false' in out
    assert '"shadow": false' in out


def test_real_network_is_denied(tmp_path):
    provider = _provider_or_skip()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    code, out, _ = asyncio.run(_run(provider, str(workspace), """
        import json, socket
        result = {}
        for label, address in (("public", ("1.1.1.1", 80)), ("host", ("127.0.0.1", 5432))):
            sock = socket.socket()
            sock.settimeout(1)
            try:
                sock.connect(address)
                result[label] = True
            except OSError:
                result[label] = False
            finally:
                sock.close()
        print(json.dumps(result))
    """))
    assert code == 0
    assert '"public": false' in out
    assert '"host": false' in out


def test_real_cpu_and_memory_limits(tmp_path):
    provider = _provider_or_skip()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    limits = IsolationLimits(cpu_seconds=1, memory_mb=256, max_processes=32)

    code, out, _ = asyncio.run(_run(provider, str(workspace), """
        items = []
        try:
            while True:
                items.append(bytearray(8 * 1024 * 1024))
        except MemoryError:
            print("memory-blocked")
    """, limits=limits))
    assert "memory-blocked" in out

    code, out, _ = asyncio.run(_run(provider, str(workspace), """
        while True:
            pass
    """, limits=limits))
    assert code in (-9, -24, 137, 152), (code, out)


@pytest.mark.skipif(os.geteuid() == 0, reason="root 会绕过 RLIMIT_NPROC")
def test_real_process_limit_blocks_fork_bomb(tmp_path):
    provider = _provider_or_skip()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    limits = IsolationLimits(cpu_seconds=5, memory_mb=256, max_processes=16)

    code, out, _ = asyncio.run(_run(provider, str(workspace), """
        import os
        spawned = 0
        try:
            while spawned < 64:
                pid = os.fork()
                if pid == 0:
                    os._exit(0)
                spawned += 1
        except OSError:
            print("fork-blocked", spawned)
    """, limits=limits))
    assert "fork-blocked" in out


def test_real_cancel_reclaims_detached_children(tmp_path):
    provider = _provider_or_skip()
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    async def scenario():
        supervisor = SandboxSupervisor(
            workspace_dir=str(workspace),
            env={"PATH": "/usr/bin:/bin"},
            provider=provider,
        )
        # The child detaches into its own session and keeps writing a heartbeat
        # in the private tmpfs. Once the sandbox init exits, the PID namespace
        # must take the child down: the heartbeat must stop growing.
        handle = await supervisor.spawn([PYTHON, "-c", textwrap.dedent("""
            import os, time
            child = os.fork()
            if child == 0:
                os.setsid()
                while True:
                    with open("/tmp/heartbeat", "a") as handle:
                        handle.write("x")
                    time.sleep(0.05)
            time.sleep(0.3)
            print("parent-exit", flush=True)
        """)], limit=2 * 1024 * 1024)
        try:
            await asyncio.wait_for(handle.process.wait(), timeout=10)
            await supervisor.terminate(handle)
            await asyncio.sleep(0.3)
            heartbeat = os.path.join(handle.prepared.root, "tmp", "heartbeat")
            first = os.path.getsize(heartbeat)
            await asyncio.sleep(0.4)
            assert os.path.getsize(heartbeat) == first
        finally:
            if handle.process.returncode is None:
                await supervisor.terminate(handle)
            await supervisor.cleanup(handle)

    asyncio.run(scenario())

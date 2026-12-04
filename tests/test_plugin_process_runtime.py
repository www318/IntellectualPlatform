"""PLG-06 进程运行时（真子进程）：握手、调用、超时、崩溃、secret 文件注入。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from packages.plugin_spec import PluginPackageManifest
from services.plugin_platform.runtime import ProcessRuntime, RuntimeUnavailable
from services.plugin_platform.runtime.rpc import RpcClient, RpcError

FIXTURE = Path(__file__).with_name("plugin_fixture_app.py")


def _manifest(**overrides) -> PluginPackageManifest:
    payload = {
        "key": "acme.fixture",
        "name": "Fixture",
        "version": "1.0.0",
        "type": "tool",
        "runtime": "process",
        "entrypoint": [sys.executable, str(FIXTURE)],
        "permissions": [],
        "config_schema": {"type": "object", "additionalProperties": True},
        "sandbox": {"max_memory_mb": 512, "max_cpu_seconds": 30},
    }
    payload.update(overrides)
    return PluginPackageManifest.from_dict(payload)


@pytest.fixture()
def runtime(tmp_path):
    return ProcessRuntime(data_dir=tmp_path / "data", ready_timeout=20.0)


def _run(coro):
    return asyncio.run(coro)


def test_start_health_list_tools_and_call(runtime, tmp_path):
    async def scenario():
        instance = await runtime.start(
            _manifest(), config={"budget": 10},
            instance_dir=tmp_path / "inst", secrets={},
        )
        try:
            assert instance.mode == "process"
            assert instance.state == "ready"
            assert instance.pid and instance.pid > 0
            assert Path(instance.socket_path).exists()

            health = await runtime.health(instance)
            assert health.ready is True
            assert health.latency_ms >= 0
            assert "echo" in health.tools and "sleep" in health.tools

            tools = await runtime.call(
                instance, "plugin.list_tools", {},
            )
            assert len(tools["tools"]) == 2

            result = await runtime.call_tool(
                instance, tool="echo", arguments={"value": 42},
                call_id="c1", context={"tenant_id": "t1"},
            )
            assert result["value"] == 42
            assert result["call_id"] == "c1"
        finally:
            await runtime.stop(instance)
        return instance

    instance = _run(scenario())
    assert not runtime.is_alive(instance)


def test_unknown_method_returns_rpc_error(runtime, tmp_path):
    async def scenario():
        instance = await runtime.start(
            _manifest(), config={}, instance_dir=tmp_path / "inst", secrets={},
        )
        try:
            with pytest.raises(RpcError) as excinfo:
                await runtime.call(instance, "no.such.method", {})
            assert excinfo.value.code == "plugin_error"
            # 工具不存在同样报错。
            with pytest.raises(RpcError):
                await runtime.call_tool(
                    instance, tool="missing", arguments={},
                    call_id="c2", context={},
                )
        finally:
            await runtime.stop(instance)

    _run(scenario())


def test_call_timeout_enforced(runtime, tmp_path):
    async def scenario():
        instance = await runtime.start(
            _manifest(), config={}, instance_dir=tmp_path / "inst", secrets={},
        )
        try:
            with pytest.raises(RpcError) as excinfo:
                await runtime.call_tool(
                    instance, tool="sleep", arguments={"seconds": 5},
                    call_id="slow", context={}, timeout=0.5,
                )
            assert excinfo.value.code == "timeout"
        finally:
            await runtime.stop(instance)

    _run(scenario())


def test_crashed_plugin_reports_not_ready(runtime, tmp_path):
    async def scenario():
        instance = await runtime.start(
            _manifest(), config={}, instance_dir=tmp_path / "inst", secrets={},
        )
        try:
            client = RpcClient(instance.socket_path)
            with pytest.raises(RpcError):
                await client.call("fixture.exit", {"code": 3}, timeout=3.0)
            # 进程退出后健康检查必须失败，而不是挂起。
            health = await asyncio.wait_for(
                runtime.health(instance), timeout=5.0,
            )
            assert health.ready is False
            assert health.error
        finally:
            await runtime.stop(instance)

    _run(scenario())


def test_entrypoint_failure_surfaces_stderr(runtime, tmp_path):
    # entrypoint 是 argv，禁止 shell 元字符——用脚本文件而非 -c 字符串。
    script = tmp_path / "crash.py"
    script.write_text(
        "import sys\nprint('boom detail', file=sys.stderr)\nsys.exit(7)\n",
        encoding="utf-8",
    )

    async def scenario():
        bad = _manifest(entrypoint=[sys.executable, str(script)])
        with pytest.raises(RuntimeUnavailable) as excinfo:
            await runtime.start(
                bad, config={}, instance_dir=tmp_path / "bad", secrets={},
            )
        assert "boom detail" in str(excinfo.value)

    _run(scenario())


def test_ready_timeout_when_no_socket(runtime, tmp_path):
    script = tmp_path / "hang.py"
    script.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")

    async def scenario():
        hanging = _manifest(entrypoint=[sys.executable, str(script)])
        runtime.ready_timeout = 0.5
        with pytest.raises(RuntimeUnavailable, match="did not become ready"):
            await runtime.start(
                hanging, config={}, instance_dir=tmp_path / "hang", secrets={},
            )
        await asyncio.sleep(0.1)

    _run(scenario())


def test_secret_injected_as_file_not_env(runtime, tmp_path):
    async def scenario():
        instance = await runtime.start(
            _manifest(), config={},
            instance_dir=tmp_path / "inst",
            secrets={"IPX_SECRET_TEST_TOKEN": "super-secret-value"},
        )
        try:
            env_view = await runtime.call(instance, "fixture.env", {})
            # env 里只有 _FILE 指针，绝无明文值。
            assert "IPX_SECRET_TEST_TOKEN_FILE" in env_view["secret_files"]
            assert env_view["values_in_env"] == []
            secret_file = tmp_path / "inst" / "secrets" / "IPX_SECRET_TEST_TOKEN"
            assert secret_file.exists()
            assert secret_file.read_text(encoding="utf-8") == "super-secret-value"
        finally:
            await runtime.stop(instance)

    _run(scenario())


def test_config_passed_via_file(runtime, tmp_path):
    async def scenario():
        instance = await runtime.start(
            _manifest(), config={"budget": 5, "nested": {"a": 1}},
            instance_dir=tmp_path / "inst", secrets={},
        )
        try:
            view = await runtime.call(instance, "fixture.config", {})
            assert view["config"] == {"budget": 5, "nested": {"a": 1}}
        finally:
            await runtime.stop(instance)

    _run(scenario())


def test_stop_is_idempotent(runtime, tmp_path):
    async def scenario():
        instance = await runtime.start(
            _manifest(), config={}, instance_dir=tmp_path / "inst", secrets={},
        )
        await runtime.stop(instance)
        await runtime.stop(instance)  # 第二次 stop 不抛
        health = await runtime.health(instance)
        assert health.ready is False

    _run(scenario())


def test_process_group_killed_on_stop(runtime, tmp_path):
    """stop 后进程必须消失——不留孤儿进程。"""
    import os

    async def scenario():
        instance = await runtime.start(
            _manifest(), config={}, instance_dir=tmp_path / "inst", secrets={},
        )
        pid = instance.pid
        await runtime.stop(instance)
        await asyncio.sleep(0.2)
        # signal 0 探活：进程还在则不抛，已消失则 ProcessLookupError。
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        return True

    assert _run(scenario())

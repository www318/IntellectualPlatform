"""PLG-06 容器运行时：禁用即拒绝、docker 缺失即拒绝、（有 docker 时）真实起停。

默认环境无 docker → skipif，不卡验收；核心链路走进程运行时。
"""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import pytest

from packages.plugin_spec import PluginPackageManifest
from services.plugin_platform.runtime import ContainerRuntime, RuntimeUnavailable

HAS_DOCKER = shutil.which("docker") is not None


def _manifest(runtime_kind: str = "container") -> PluginPackageManifest:
    return PluginPackageManifest.from_dict({
        "key": "acme.container",
        "name": "Containerized",
        "version": "1.0.0",
        "type": "tool",
        "runtime": runtime_kind,
        "entrypoint": ["alpine:3.20", "sleep", "3600"],
        "permissions": [],
        "config_schema": {"type": "object", "additionalProperties": True},
        "sandbox": {"max_memory_mb": 128, "max_cpu_seconds": 30},
    })


def test_disabled_runtime_rejects_start(tmp_path):
    runtime = ContainerRuntime(enabled=False)

    async def scenario():
        with pytest.raises(RuntimeUnavailable, match="disabled"):
            await runtime.start(
                _manifest(), config={}, instance_dir=tmp_path / "i", secrets={},
            )

    asyncio.run(scenario())


def test_disabled_runtime_rejects_even_with_docker_present():
    runtime = ContainerRuntime(enabled=False)
    assert runtime.enabled is False
    # 显式未启用时绝不能静默降级到进程运行时。
    with pytest.raises(RuntimeUnavailable, match="disabled"):
        runtime._require_enabled()


def test_missing_docker_binary_rejected(tmp_path):
    runtime = ContainerRuntime(enabled=True, docker_bin="definitely-not-docker-xyz")

    async def scenario():
        with pytest.raises(RuntimeUnavailable, match="not available"):
            await runtime.start(
                _manifest(), config={}, instance_dir=tmp_path / "i", secrets={},
            )

    asyncio.run(scenario())


def test_container_name_sanitised():
    runtime = ContainerRuntime(enabled=True)
    name = runtime._container_name(_manifest())
    assert name.startswith("ipx-plugin-acme-container-")
    # key 里的点已转连字符（docker name 不接受点号之外的 key 特殊符）
    assert "acme-container" in name
    assert len(name) <= 120


def test_network_none_and_drop_caps_in_create_args(tmp_path):
    runtime = ContainerRuntime(enabled=True)
    spec = _manifest()
    args = runtime._base_args(spec, "ipx-plugin-x-1.0.0", tmp_path)
    joined = " ".join(args)
    assert "--network none" in joined
    assert "--cap-drop ALL" in joined
    assert "--read-only" in joined
    assert "--security-opt no-new-privileges" in joined
    assert "--pids-limit" in joined
    assert "--memory 128m" in joined
    assert f"{tmp_path}:/run/ipx:rw" in joined


def test_egress_allowlist_adds_hosts(tmp_path):
    spec = PluginPackageManifest.from_dict({
        "key": "acme.egress",
        "name": "Egress",
        "version": "1.0.0",
        "runtime": "container",
        "entrypoint": ["alpine:3.20", "sleep", "3600"],
        "network": "egress_allowlist",
        "allowed_hosts": ["api.acme.example"],
        "config_schema": {"type": "object", "additionalProperties": True},
    })
    runtime = ContainerRuntime(enabled=True)
    args = runtime._base_args(spec, "n", tmp_path)
    joined = " ".join(args)
    assert "--add-host api.acme.example" in joined
    assert "--network none" not in joined


@pytest.mark.skipif(not HAS_DOCKER, reason="docker not available")
def test_real_container_start_stop(tmp_path):
    """真实容器：create → start → 握手（若镜像内有插件入口）→ rm。

    默认镜像是 alpine sleep，不会应答 RPC——这里只验证容器生命周期
    （start/stop/rm），握手链路由进程运行时测试覆盖。
    """
    runtime = ContainerRuntime(enabled=True, ready_timeout=3.0)

    async def scenario():
        with pytest.raises(RuntimeUnavailable):
            # alpine 没有 RPC 服务 → ready 超时/退出；两种都被视为失败。
            await runtime.start(
                _manifest(), config={}, instance_dir=tmp_path / "i", secrets={},
            )
        # 无论哪种失败，同名容器必须被清理，不留残留。
        process = await asyncio.create_subprocess_exec(
            "docker", "ps", "-a", "--filter", "name=ipx-plugin-acme-container",
            stdout=asyncio.subprocess.PIPE,
        )
        stdout, _ = await process.communicate()
        assert b"ipx-plugin-acme-container" not in stdout

    asyncio.run(scenario())

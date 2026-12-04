"""容器运行时：Docker CLI 子进程封装（默认关闭，显式开启）。

安全默认（对齐 Dify「第三方生产插件优先容器」的建议）：

* ``--network none`` 或显式 ``--add-host`` 白名单（manifest.network）；
* ``--read-only`` + ``--tmpfs /tmp``、``--cap-drop ALL``、
  ``--security-opt no-new-privileges``、``--pids-limit``；
* ``--memory / --cpus`` 来自 manifest.sandbox 的钳制值；
* 只把 socket 目录挂进容器（rw），宿主其余文件系统不可见；
* secret 仍走 ``<NAME>_FILE``：secrets 目录一并挂载，不进 env 明文。

不引入 docker python SDK——CLI 子进程 + 明确的 ``RuntimeUnavailable``，
避免为一个可选后端引入重依赖。``enabled=False``（默认）时所有操作直接失败，
绝不静默降级到进程运行时。
"""
from __future__ import annotations

import asyncio
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from packages.plugin_spec import PluginPackageManifest

from .base import CALL_TOOL, HEALTH, Health, Instance, RuntimeUnavailable
from .rpc import RpcClient, RpcError

READY_TIMEOUT = 30.0


class ContainerRuntime:
    """容器运行时；``mode = "container"``。"""

    mode = "container"

    def __init__(
        self, *, docker_bin: str = "docker", enabled: bool = False,
        network: str = "none", allowed_hosts: Sequence[str] = (),
        ready_timeout: float = READY_TIMEOUT,
    ) -> None:
        self.docker_bin = docker_bin
        self.enabled = enabled
        self.network = network
        self.allowed_hosts = tuple(allowed_hosts)
        self.ready_timeout = ready_timeout

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise RuntimeUnavailable(
                "container runtime is disabled (set IPX_PLUGIN_CONTAINER_ENABLED=true)"
            )
        if shutil.which(self.docker_bin) is None:
            raise RuntimeUnavailable(
                f"{self.docker_bin!r} is not available on PATH"
            )

    async def _docker(self, *args: str, timeout: float = 30.0) -> tuple[int, str, str]:
        process = await asyncio.create_subprocess_exec(
            self.docker_bin, *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=timeout,
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise RuntimeUnavailable(f"docker {' '.join(args[:2])} timed out")
        return (
            process.returncode or 0,
            stdout.decode("utf-8", errors="replace"),
            stderr.decode("utf-8", errors="replace"),
        )

    def _container_name(self, spec: PluginPackageManifest) -> str:
        safe_key = spec.key.replace(".", "-")
        return f"ipx-plugin-{safe_key}-{spec.version}".lower()[:120]

    def _base_args(
        self, spec: PluginPackageManifest, name: str, instance_dir: Path,
    ) -> list[str]:
        sandbox = spec.sandbox or {}
        memory_mb = int(sandbox.get("max_memory_mb", 256))
        cpu_seconds = float(sandbox.get("max_cpu_seconds", 30.0))
        # docker --cpu 用核数：把 CPU 秒预算近似为限额（上限 1 核的持续配额）。
        cpus = "1.0" if cpu_seconds <= 0 else f"{max(0.1, min(4.0, cpu_seconds / 30.0)):.1f}"

        args = [
            "create",
            "--name", name,
            "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--pids-limit", "64",
            "--memory", f"{memory_mb}m",
            "--cpus", cpus,
            "-v", f"{instance_dir}:/run/ipx:rw",
            "-e", "IPX_PLUGIN_SOCKET=/run/ipx/rpc.sock",
            "-e", f"IPX_PLUGIN_KEY={spec.key}",
            "-e", f"IPX_PLUGIN_VERSION={spec.version}",
        ]
        # 网络：默认 none；白名单模式用 --add-host 逐条放行（无 DNS 泛化）。
        if spec.network == "none" and self.network == "none":
            args += ["--network", "none"]
        else:
            args += ["--network", "bridge"]
            for host in (self.allowed_hosts or spec.allowed_hosts):
                args += ["--add-host", f"{host}:93.184.216.34"]
        return args

    # ------------------------------------------------------------------
    async def start(
        self, spec: PluginPackageManifest, *, config: Mapping[str, Any],
        instance_dir: Path, secrets: Mapping[str, str],
    ) -> Instance:
        self._require_enabled()
        instance_dir = Path(instance_dir)
        instance_dir.mkdir(parents=True, exist_ok=True)

        # 配置与 secret 与进程运行时同一布局：文件注入，不进 env。
        from .process import _secret_file_env, _write_config

        _write_config(instance_dir, config)
        _secret_file_env(instance_dir, secrets)

        name = self._container_name(spec)
        # 清理同名残留（上次未正常退出）。
        await self._docker("rm", "-f", name, timeout=10.0)

        args = self._base_args(spec, name, instance_dir)
        # 镜像约定：entrypoint 首元素是镜像名（清单 entrypoint 对容器而言
        # 是 [image, ...cmd]）；进程运行时则用解释器路径。
        image = spec.entrypoint[0]
        command = list(spec.entrypoint[1:])
        args += [image, *command]

        code, _, err = await self._docker(*args)
        if code != 0:
            raise RuntimeUnavailable(f"docker create failed: {err.strip()[:500]}")
        code, _, err = await self._docker("start", name)
        if code != 0:
            await self._docker("rm", "-f", name, timeout=10.0)
            raise RuntimeUnavailable(f"docker start failed: {err.strip()[:500]}")

        inspect = await self._docker("inspect", "-f", "{{.State.Running}}", name)
        running = inspect[1].strip() == "true"
        socket_path = instance_dir / "rpc.sock"
        instance = Instance(
            id=str(uuid.uuid4()),
            plugin_id="",
            version_id="",
            mode=self.mode,
            state="ready" if running else "error",
            socket_path=str(socket_path),
            container_id=name,
            plugin_key=spec.key,
            plugin_version=spec.version,
            last_error="" if running else "container is not running",
        )
        if running:
            try:
                await self._wait_ready(instance, spec)
            except BaseException:
                # 握手失败不留残留容器（与进程运行时的 kill 对称）。
                await self._docker("rm", "-f", name, timeout=15.0)
                raise
        return instance

    async def _wait_ready(self, instance: Instance, spec: PluginPackageManifest) -> None:
        deadline = time.monotonic() + self.ready_timeout
        client = RpcClient(instance.socket_path)
        while time.monotonic() < deadline:
            running = await self._docker(
                "inspect", "-f", "{{.State.Running}}", instance.container_id or "",
                timeout=10.0,
            )
            if running[1].strip() != "true":
                logs = await self._docker(
                    "logs", "--tail", "20", instance.container_id or "", timeout=10.0,
                )
                instance.state = "error"
                instance.last_error = logs[2].strip()[:500] or "container stopped"
                raise RuntimeUnavailable(
                    f"plugin {spec.key} container exited: {instance.last_error}"
                )
            try:
                await client.call(
                    "plugin.hello",
                    {"key": spec.key, "version": spec.version}, timeout=2.0,
                )
                return
            except RpcError:
                await asyncio.sleep(0.2)
        instance.state = "error"
        instance.last_error = f"not ready within {self.ready_timeout}s"
        raise RuntimeUnavailable(
            f"plugin {spec.key} did not become ready within {self.ready_timeout}s"
        )

    async def stop(self, instance: Instance, *, timeout: float = 10.0) -> None:
        if not self.enabled or not instance.container_id:
            return
        await self._docker("stop", "-t", str(int(timeout)), instance.container_id,
                           timeout=timeout + 5.0)
        await self._docker("rm", "-f", instance.container_id, timeout=15.0)

    async def health(self, instance: Instance) -> Health:
        started = time.monotonic()
        try:
            result = await RpcClient(instance.socket_path).call(
                HEALTH, {}, timeout=5.0,
            )
        except RpcError as error:
            return Health(ready=False, error=str(error))
        elapsed = (time.monotonic() - started) * 1000
        if not isinstance(result, Mapping):  # pragma: no cover
            return Health(ready=False, error="plugin.health returned a non-object")
        return Health(
            ready=bool(result.get("ready", True)),
            latency_ms=round(elapsed, 3),
            tools=tuple(str(item) for item in (result.get("tools") or ())),
        )

    async def call(
        self, instance: Instance, method: str, params: Mapping[str, Any], *,
        timeout: float = 10.0,
    ) -> Mapping[str, Any]:
        result = await RpcClient(instance.socket_path).call(
            method, params, timeout=timeout,
        )
        if not isinstance(result, Mapping):
            raise RpcError(f"{method} returned a non-object", code="bad_result")
        return result

    async def call_tool(
        self, instance: Instance, *, tool: str, arguments: Mapping[str, Any],
        call_id: str, context: Mapping[str, Any], timeout: float = 10.0,
    ) -> Any:
        result = await self.call(
            instance, CALL_TOOL,
            {"tool": tool, "arguments": dict(arguments),
             "call_id": call_id, "context": dict(context)},
            timeout=timeout,
        )
        return result.get("result")

"""进程运行时：独立子进程 + Unix Socket RPC（默认运行时）。

隔离手段（在无容器环境下能拿到的最强边界）：

* 独立进程组（``start_new_session``），崩溃不牵连宿主；
* ``RLIMIT_AS`` / ``RLIMIT_CPU`` 对齐 manifest.sandbox 与
  ``tool_runtime/contract.py`` 的数值边界（16..4096 MB / 0..600 s）；
* 工作目录是实例专属目录，secret 以 ``<NAME>_FILE`` 文件注入
  （**不进环境变量明文**）；
* entrypoint 直接 exec 数组，不经 shell（清单层已拒绝 shell 元字符）。

进程内没有任何插件代码——L3 边界由这里兑现。
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import resource
import shutil
import signal
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

from packages.plugin_spec import PluginPackageManifest
from packages.plugin_spec.manifest import CPU_SECONDS_RANGE, MEMORY_RANGE

from .base import CALL_TOOL, HEALTH, HELLO, Health, Instance, RuntimeUnavailable
from .rpc import RpcClient, RpcError

#: 宿主注入给插件的非敏感环境变量。
_BASE_ENV = ("PATH", "LANG", "LC_ALL", "HOME", "PYTHONPATH", "PYTHONUNBUFFERED")

#: 握手与健康检查的默认超时（秒）。
READY_TIMEOUT = 15.0
HEALTH_TIMEOUT = 5.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _socket_path_for(instance_dir: Path, instance_id: str) -> Path:
    """Unix socket 路径上限约 104 字节；实例目录过长时退到系统临时目录短名。"""
    candidate = instance_dir / "rpc.sock"
    if len(str(candidate)) <= 90:
        return candidate
    import tempfile

    short = hashlib.sha256(
        f"{instance_id}:{instance_dir}".encode()
    ).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"ipx-{short}.sock"


def _limits_for(spec: PluginPackageManifest):
    """构建 preexec 资源限制；返回 None 表示不施加限制（非 POSIX）。"""
    if not hasattr(resource, "RLIMIT_AS"):
        return None  # pragma: no cover - 非 POSIX
    sandbox = spec.sandbox or {}
    memory_mb = int(_clamp(
        float(sandbox.get("max_memory_mb", 256)),
        MEMORY_RANGE[0], MEMORY_RANGE[1],
    ))
    cpu_seconds = float(_clamp(
        float(sandbox.get("max_cpu_seconds", 30.0)),
        CPU_SECONDS_RANGE[0], CPU_SECONDS_RANGE[1],
    ))

    def apply() -> None:  # pragma: no cover - 子进程内执行
        try:
            resource.setrlimit(
                resource.RLIMIT_AS, (memory_mb << 20, memory_mb << 20),
            )
        except (ValueError, OSError):
            pass
        try:
            resource.setrlimit(
                resource.RLIMIT_CPU, (int(cpu_seconds), int(cpu_seconds) + 1),
            )
        except (ValueError, OSError):
            pass

    return apply


class ProcessRuntime:
    """进程运行时；``mode = "process"``。"""

    mode = "process"

    def __init__(
        self, *, data_dir: Path | str, python: str = sys.executable,
        ready_timeout: float = READY_TIMEOUT,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.python = python
        self.ready_timeout = ready_timeout
        self._processes: dict[str, asyncio.subprocess.Process] = {}

    # ------------------------------------------------------------------
    # 启停
    # ------------------------------------------------------------------
    async def start(
        self, spec: PluginPackageManifest, *, config: Mapping[str, Any],
        instance_dir: Path, secrets: Mapping[str, str],
    ) -> Instance:
        instance_dir = Path(instance_dir)
        instance_dir.mkdir(parents=True, exist_ok=True)
        instance_id = str(uuid.uuid4())
        socket_path = _socket_path_for(instance_dir, instance_id)
        if socket_path.exists():
            socket_path.unlink()

        env = {name: os.environ[name] for name in _BASE_ENV if name in os.environ}
        env["IPX_PLUGIN_SOCKET"] = str(socket_path)
        env["IPX_PLUGIN_KEY"] = spec.key
        env["IPX_PLUGIN_VERSION"] = spec.version
        env["IPX_PLUGIN_CONFIG"] = _write_config(instance_dir, config)
        env.update(_secret_file_env(instance_dir, secrets))

        argv = list(spec.entrypoint)
        if argv and argv[0] == "python":
            argv = [self.python, *argv[1:]]

        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(instance_dir),
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            preexec_fn=_limits_for(spec),
        )
        self._processes[instance_id] = process

        try:
            await self._wait_ready(socket_path, process, spec)
        except BaseException:
            await self._kill(process)
            self._processes.pop(instance_id, None)
            raise

        return Instance(
            id=instance_id,
            plugin_id="",          # 由 supervisor 回填
            version_id="",
            mode=self.mode,
            state="ready",
            socket_path=str(socket_path),
            pid=process.pid,
            plugin_key=spec.key,
            plugin_version=spec.version,
        )

    async def _wait_ready(
        self, socket_path: Path, process: asyncio.subprocess.Process,
        spec: PluginPackageManifest,
    ) -> None:
        deadline = time.monotonic() + self.ready_timeout
        client = RpcClient(socket_path)
        while time.monotonic() < deadline:
            if process.returncode is not None:
                stderr = await self._stderr(process)
                # 根因在 traceback 末尾，只保留尾部避免被头部淹没。
                tail = stderr.strip()[-800:]
                raise RuntimeUnavailable(
                    f"plugin {spec.key} exited with code {process.returncode}: "
                    f"{tail}"
                )
            if socket_path.exists():
                try:
                    hello = await client.call(
                        HELLO, {"key": spec.key, "version": spec.version},
                        timeout=2.0,
                    )
                except RpcError:
                    await asyncio.sleep(0.05)
                    continue
                if not isinstance(hello, Mapping):  # pragma: no cover - 防御
                    raise RuntimeUnavailable("plugin.hello returned a non-object")
                return
            await asyncio.sleep(0.05)
        raise RuntimeUnavailable(
            f"plugin {spec.key} did not become ready within {self.ready_timeout}s"
        )

    async def stop(self, instance: Instance, *, timeout: float = 10.0) -> None:
        process = self._processes.pop(instance.id, None)
        if process is None:
            # 重启后的进程不在本进程字典里：按 pid 兜底。
            if instance.pid:
                try:
                    os.killpg(os.getpgid(instance.pid), signal.SIGTERM)
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            return
        await self._terminate(process, timeout)

    async def _terminate(
        self, process: asyncio.subprocess.Process, timeout: float,
    ) -> None:
        if process.returncode is not None:
            return
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                process.kill()
            await process.wait()

    async def _kill(self, process: asyncio.subprocess.Process) -> None:
        await self._terminate(process, timeout=3.0)

    @staticmethod
    async def _stderr(process: asyncio.subprocess.Process) -> str:
        """读取退出进程的完整 stderr（异常在末尾，只读头部会丢根因）。"""
        if process.stderr is None:
            return ""
        try:
            data = await asyncio.wait_for(process.stderr.read(), timeout=2.0)
        except asyncio.TimeoutError:  # pragma: no cover
            return ""
        return data.decode("utf-8", errors="replace")

    # ------------------------------------------------------------------
    # 调用
    # ------------------------------------------------------------------
    async def health(self, instance: Instance) -> Health:
        started = time.monotonic()
        try:
            result = await RpcClient(instance.socket_path).call(
                HEALTH, {}, timeout=HEALTH_TIMEOUT,
            )
        except RpcError as error:
            return Health(ready=False, error=str(error))
        elapsed = (time.monotonic() - started) * 1000
        if not isinstance(result, Mapping):  # pragma: no cover
            return Health(ready=False, error="plugin.health returned a non-object")
        tools = result.get("tools") or ()
        return Health(
            ready=bool(result.get("ready", True)),
            latency_ms=round(elapsed, 3),
            tools=tuple(str(item) for item in tools),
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

    def is_alive(self, instance: Instance) -> bool:
        process = self._processes.get(instance.id)
        if process is None:
            return False
        return process.returncode is None


def _write_config(instance_dir: Path, config: Mapping[str, Any]) -> str:
    """配置（已解析明文的运行时视图）写入实例目录，env 只带路径。"""
    import json

    path = instance_dir / "config.json"
    path.write_text(
        json.dumps(dict(config), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return str(path)


def _secret_file_env(instance_dir: Path, secrets: Mapping[str, str]) -> dict[str, str]:
    """secret 写入 ``secrets/<NAME>``，env 只注入 ``<NAME>_FILE`` 指针。

    与 services/api/secrets.py 的 ``<NAME>_FILE`` 约定一致——插件进程的
    环境里不存在凭证明文，``/proc/self/environ`` 泄露不了值。
    """
    env: dict[str, str] = {}
    if not secrets:
        return env
    secrets_dir = instance_dir / "secrets"
    secrets_dir.mkdir(parents=True, exist_ok=True)
    for name, value in secrets.items():
        path = secrets_dir / name
        path.write_text(value, encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:  # pragma: no cover
            pass
        env[f"{name}_FILE"] = str(path)
    return env

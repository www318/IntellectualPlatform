"""Linux execution isolation via bubblewrap.

This provider composes Linux namespaces with a deliberately minimal filesystem
view. It is the first *real* isolation boundary for external Harnesses; every
claim it makes is checked by a probe that actually starts a sandbox, not by
looking for a binary on ``PATH``.

Boundary (what the sandbox enforces):

* mount namespace — only ``/usr``, ``/opt``, runtime libraries and ``/etc``
  metadata files are visible read-only; the workspace is read-only; host HOME,
  SSH credentials, other projects, container sockets and ``/etc/shadow`` are
  simply absent;
* network namespace — no host interfaces or routes; outbound connections fail;
* PID namespace — the Harness cannot see host processes, and its whole tree is
  killed when the sandbox init exits;
* user namespace + ``--cap-drop ALL`` + ``--clearenv`` — no host privileges and
  no inherited secrets;
* resource limits — ``ulimit`` is applied inside the sandbox for CPU time,
  address space, process count and open files. These are **per-process**
  rlimits, not whole-tree cgroup quotas; :attr:`IsolationProbe.limits_scope`
  says so explicitly.

Not delivered here: cgroup v2 tree quotas, seccomp syscall filtering, and a
macOS provider. Those stay ``unsupported`` until proven.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Sequence

from services.agent_runtime.isolation import (
    IsolationError,
    IsolationLimits,
    IsolationProbe,
    SandboxHandle,
    SandboxSpec,
    terminate_process_group,
)

PROBE_TIMEOUT_SECONDS = 30
PROBE_TTL_ENV = "IPX_ISOLATION_PROBE_TTL_SECONDS"
DEFAULT_PROBE_TTL = 300

_BWRAP_CANDIDATES = ("bwrap", "/usr/bin/bwrap", "/bin/bwrap")
_SHELL_CANDIDATES = ("/bin/bash", "/usr/bin/bash")
_SAFE_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ")

#: Python probe run *inside* the sandbox. Every check is a counter-test: a
#: broken mount, network or rlimit setup makes the provider ``unsupported``.
_PROBE_SCRIPT = r"""
import json, os, resource, socket

def limit(name):
    return resource.getrlimit(getattr(resource, name))[0]

workspace = os.environ.get("IPX_PROBE_WORKSPACE", "")
outside = os.environ.get("IPX_PROBE_OUTSIDE", "")
result = {
    "home": os.environ.get("HOME"),
    "env": sorted(os.environ),
    "cpu": limit("RLIMIT_CPU"),
    "address_space": limit("RLIMIT_AS"),
    "nproc": limit("RLIMIT_NPROC"),
}
try:
    with open(os.path.join(workspace, "write-probe"), "w") as handle:
        handle.write("x")
    result["workspace_writable"] = True
except OSError:
    result["workspace_writable"] = False
result["outside_visible"] = bool(outside) and os.path.exists(outside)
try:
    result["pid_count"] = len([p for p in os.listdir("/proc") if p.isdigit()])
except OSError:
    result["pid_count"] = 999
sock = socket.socket()
sock.settimeout(1)
try:
    sock.connect(("1.1.1.1", 80))
    result["network"] = True
except OSError:
    result["network"] = False
finally:
    sock.close()
print(json.dumps(result))
"""

_PROBE_CACHE: dict[str, tuple[float, IsolationProbe]] = {}


def reset_probe_cache() -> None:
    """Drop cached probe results (tests and deployment re-checks)."""
    _PROBE_CACHE.clear()


@dataclass
class PreparedSandbox:
    root: str
    args: list[str]
    spec: SandboxSpec
    shell: str
    bwrap: str
    version: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _find_executable(candidates: Sequence[str]) -> str | None:
    for candidate in candidates:
        found = shutil.which(candidate) if os.sep not in candidate else candidate
        if found and os.path.isfile(found) and os.access(found, os.X_OK):
            return found
    return None


def _bwrap_version(bwrap: str) -> str:
    try:
        done = subprocess.run(
            [bwrap, "--version"], capture_output=True, text=True, timeout=5, check=False,
        )
        return (done.stdout or done.stderr).strip().splitlines()[0].removeprefix("bubblewrap ")[:80]
    except (OSError, subprocess.SubprocessError, IndexError):
        return "unknown"


def _base_mount_args() -> list[str]:
    """Read-only system mounts plus symlinks for the merged-/usr layout."""
    args: list[str] = []
    for path in ("/usr", "/opt"):
        if os.path.isdir(path):
            args += ["--ro-bind", path, path]
    for link, target in (
        ("/bin", "usr/bin"),
        ("/sbin", "usr/sbin"),
        ("/lib", "usr/lib"),
        ("/lib64", "usr/lib64"),
        ("/lib32", "usr/lib32"),
    ):
        if os.path.exists(os.path.join("/usr", target.removeprefix("usr/"))):
            args += ["--symlink", target, link]
    for name in (
        "ld.so.cache", "ld.so.conf", "localtime", "passwd", "group",
        "nsswitch.conf", "hosts", "resolv.conf",
    ):
        path = os.path.join("/etc", name)
        if os.path.isfile(path):
            args += ["--ro-bind", path, path]
    for name in ("alternatives", "ssl/certs"):
        path = os.path.join("/etc", name)
        if os.path.isdir(path):
            args += ["--ro-bind", path, path]
    return args


def _command_mounts(command: Sequence[str], workspace_dir: str) -> list[str]:
    """Make the executable and explicit path arguments visible, read-only.

    Wrapper commands such as ``python3 /app/runner.py`` are common; mounting
    only ``command[0]`` would hide the script. Absolute path arguments that
    exist on the host get their parent directory mounted read-only. ``/home``,
    ``/root``, ``/etc``, ``/var``, ``/run`` and kernel filesystems are refused.
    """
    if not command:
        return []
    workspace = os.path.realpath(workspace_dir)
    mounts: list[str] = []
    seen: set[str] = set()

    def consider(path: str, *, mount: bool = True) -> None:
        raw = os.path.abspath(path)
        real = os.path.realpath(path)
        for candidate in (real, raw):
            if candidate == workspace or candidate.startswith(workspace + os.sep):
                return
            for prefix in ("/usr", "/opt", "/bin", "/sbin", "/lib", "/lib64"):
                if candidate == prefix or candidate.startswith(prefix + os.sep):
                    return
        parent = os.path.dirname(real)
        forbidden = ("/home", "/root", "/etc", "/var", "/proc", "/sys", "/dev", "/run")
        for path_candidate in (parent, os.path.dirname(raw)):
            if path_candidate == os.sep or any(
                path_candidate == item or path_candidate.startswith(item + os.sep)
                for item in forbidden
            ):
                raise IsolationError(
                    f"命令引用了未授权目录，隔离 Provider 拒绝启动：{path}",
                )
        if mount and parent not in seen:
            seen.add(parent)
            mounts.extend(["--ro-bind", parent, parent])

    # A bare command (``npx``, ``node``) is resolved through PATH *inside* the
    # sandbox; never mount the platform's own cwd for it.
    if os.path.isabs(command[0]):
        consider(command[0], mount=os.path.exists(command[0]))
    for argument in command[1:]:
        if not isinstance(argument, str) or not argument.startswith("/"):
            continue
        if not os.path.exists(argument):
            continue
        consider(argument)
        if len(seen) >= 8:
            break
    return mounts


def _env_args(spec: SandboxSpec) -> list[str]:
    """Only an explicit allowlist crosses into the sandbox.

    Host ``HOME``, ``SHELL``, ``USER``, ``SSH_AUTH_SOCK`` and every other
    variable are dropped by ``--clearenv``; HOME points at a private writable
    directory and TMPDIR at a private tmpfs.
    """
    args: list[str] = []
    for key in _SAFE_ENV:
        value = spec.env.get(key)
        if value:
            args += ["--setenv", key, value]
    if not spec.env.get("PATH"):
        args += ["--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin"]
    args += ["--setenv", "HOME", "/home/ipx", "--setenv", "TMPDIR", "/tmp"]
    for key, value in spec.env.items():
        if key.startswith("IPX_") and isinstance(value, str) and value and "\x00" not in value:
            args += ["--setenv", key, value]
    return args


def _wrapper(shell: str, limits: IsolationLimits) -> list[str]:
    """Apply per-process rlimits, then exec the real command."""
    commands = [
        f"ulimit -t {int(limits.cpu_seconds)}",
        f"ulimit -v {int(limits.memory_mb) * 1024}",
        "ulimit -n 1024",
    ]
    if shell.endswith("bash"):
        commands.append(f"ulimit -u {int(limits.max_processes)}")
    commands.append('exec "$@"')
    return [shell, "-c", "; ".join(commands), "ipx-sandbox"]


class LinuxBubblewrapProvider:
    """Bubblewrap-backed :class:`IsolationProvider` for Linux."""

    name = "bubblewrap"

    def __init__(self, *, bwrap: str | None = None):
        self.bwrap = bwrap or _find_executable(_BWRAP_CANDIDATES)
        self.shell = _find_executable(_SHELL_CANDIDATES)

    # -- probe ---------------------------------------------------------

    def probe(self) -> IsolationProbe:
        if not sys.platform.startswith("linux"):
            return IsolationProbe(
                provider=self.name,
                reason="bubblewrap 只在 Linux 上可用；当前平台保持 unsupported",
            )
        if not self.bwrap:
            return IsolationProbe(
                provider=self.name,
                reason="未安装 bubblewrap（bwrap），无法提供 OS 级隔离",
            )
        if not self.shell:
            return IsolationProbe(
                provider=self.name,
                reason="缺少 bash，无法同时限制 CPU/内存/进程数（需要 ulimit -u）",
            )
        key = f"{self.bwrap}:{self.shell}:{_host_key()}"
        cached = _cached_probe(key)
        if cached is not None:
            return cached
        result = self._run_probe()
        _store_probe(key, result)
        return result

    def _run_probe(self) -> IsolationProbe:
        version = _bwrap_version(self.bwrap or "bwrap")
        limits = IsolationLimits()
        base = tempfile.mkdtemp(prefix="ipx-isolation-probe-")
        workspace = os.path.join(base, "workspace")
        outside = os.path.join(base, "outside.txt")
        try:
            os.makedirs(workspace, exist_ok=True)
            with open(outside, "w", encoding="utf-8") as handle:
                handle.write("host-only")
            probe_python = "/usr/bin/python3" if os.path.isfile("/usr/bin/python3") else sys.executable
            spec = SandboxSpec(
                workspace_dir=workspace,
                env={
                    "PATH": "/usr/local/bin:/usr/bin:/bin",
                    "IPX_PROBE_WORKSPACE": workspace,
                    "IPX_PROBE_OUTSIDE": outside,
                },
                limits=limits,
            )
            prepared = self._prepare_dirs(spec)
            argv = self.build_command(prepared, [probe_python, "-c", _PROBE_SCRIPT])
            done = subprocess.run(
                argv, capture_output=True, text=True,
                timeout=PROBE_TIMEOUT_SECONDS, env={"PATH": "/usr/bin:/bin"}, check=False,
            )
            if done.returncode != 0:
                detail = (done.stderr or done.stdout or "").strip().splitlines()
                return IsolationProbe(
                    provider=self.name,
                    source=f"server:isolation:bubblewrap:{version}",
                    reason="bubblewrap 自检失败：" + (detail[-1][:300] if detail else f"exit {done.returncode}"),
                )
            payload = _last_json_line(done.stdout)
            if payload is None:
                return IsolationProbe(
                    provider=self.name,
                    source=f"server:isolation:bubblewrap:{version}",
                    reason="bubblewrap 自检没有返回有效结果",
                )
            return _interpret_probe(payload, limits, version)
        except (OSError, subprocess.SubprocessError, IsolationError) as error:
            return IsolationProbe(
                provider=self.name,
                source=f"server:isolation:bubblewrap:{version}",
                reason=f"bubblewrap 自检异常：{error}"[:300],
            )
        finally:
            shutil.rmtree(base, ignore_errors=True)

    # -- lifecycle -----------------------------------------------------

    async def prepare(self, spec: SandboxSpec) -> PreparedSandbox:
        return self._prepare_dirs(spec)

    def _prepare_dirs(self, spec: SandboxSpec) -> PreparedSandbox:
        if not sys.platform.startswith("linux"):
            raise IsolationError("bubblewrap 只在 Linux 上可用")
        if not self.bwrap or not self.shell:
            raise IsolationError("bubblewrap 或 bash 不可用")
        root = tempfile.mkdtemp(prefix="ipx-sandbox-")
        try:
            os.makedirs(os.path.join(root, "home"), mode=0o700)
            os.makedirs(os.path.join(root, "tmp"), mode=0o700)
        except OSError:
            shutil.rmtree(root, ignore_errors=True)
            raise
        args: list[str] = [
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--cap-drop", "ALL",
            "--clearenv",
            "--proc", "/proc",
            "--dev", "/dev",
            *_base_mount_args(),
            "--bind", os.path.join(root, "tmp"), "/tmp",
            "--bind", os.path.join(root, "home"), "/home/ipx",
            "--ro-bind", spec.workspace_dir, spec.workspace_dir,
            "--chdir", spec.workspace_dir,
            *_env_args(spec),
        ]
        return PreparedSandbox(
            root=root,
            args=args,
            spec=spec,
            shell=self.shell,
            bwrap=self.bwrap,
            version=_bwrap_version(self.bwrap),
        )

    def build_command(
        self, prepared: PreparedSandbox, command: Sequence[str],
    ) -> list[str]:
        for item in command:
            if not isinstance(item, str) or not item or "\x00" in item:
                raise IsolationError("沙箱命令包含非法参数")
        args = list(prepared.args)
        args.extend(_command_mounts(command, prepared.spec.workspace_dir))
        args.extend(_wrapper(prepared.shell, prepared.spec.limits))
        args.extend(command)
        return [prepared.bwrap, *args]

    async def spawn(
        self,
        prepared: PreparedSandbox,
        command: Sequence[str],
        *,
        stdin: Any,
        stdout: Any,
        stderr: Any,
        limit: int,
    ) -> asyncio.subprocess.Process:
        argv = self.build_command(prepared, command)
        return await asyncio.create_subprocess_exec(
            *argv,
            cwd=prepared.spec.workspace_dir,
            env={"PATH": "/usr/bin:/bin"},
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            limit=limit,
            start_new_session=True,
        )

    async def inspect(self, handle: SandboxHandle) -> dict[str, Any]:
        prepared = handle.prepared if isinstance(handle.prepared, PreparedSandbox) else None
        return {
            "provider": self.name,
            "mode": "isolated",
            "isolated": True,
            "pid": handle.process.pid,
            "returncode": handle.process.returncode,
            "limits": prepared.spec.limits.as_dict() if prepared else None,
            "limits_scope": "per_process",
            "sandbox_root": prepared.root if prepared else None,
        }

    async def terminate(self, handle: SandboxHandle) -> None:
        await terminate_process_group(handle.process)

    async def cleanup(self, handle: SandboxHandle) -> None:
        prepared = handle.prepared
        if isinstance(prepared, PreparedSandbox):
            shutil.rmtree(prepared.root, ignore_errors=True)


# ---------------------------------------------------------------------------
# probe helpers


def _host_key() -> str:
    """Validate against this host/kernel, not just the binary name."""
    try:
        stat = os.stat("/proc/sys/kernel/unprivileged_userns_clone")
        userns = stat.st_mtime_ns
    except OSError:
        userns = 0
    return f"{sys.platform}:{os.uname().release}:{userns}"


def _cached_probe(key: str) -> IsolationProbe | None:
    ttl = _probe_ttl()
    if ttl <= 0:
        return None
    cached = _PROBE_CACHE.get(key)
    if cached is None:
        return None
    stored_at, probe = cached
    if time.monotonic() - stored_at > ttl:
        _PROBE_CACHE.pop(key, None)
        return None
    return probe


def _store_probe(key: str, probe: IsolationProbe) -> None:
    if _probe_ttl() > 0:
        _PROBE_CACHE[key] = (time.monotonic(), probe)


def _probe_ttl() -> int:
    raw = os.environ.get(PROBE_TTL_ENV, "")
    try:
        return max(0, int(raw)) if raw else DEFAULT_PROBE_TTL
    except ValueError:
        return DEFAULT_PROBE_TTL


def _last_json_line(output: str) -> dict[str, Any] | None:
    for line in reversed((output or "").strip().splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _interpret_probe(
    payload: dict[str, Any], limits: IsolationLimits, version: str,
) -> IsolationProbe:
    expected_memory = int(limits.memory_mb) * 1024 * 1024
    allowed_env = set(_SAFE_ENV) | {
        "HOME", "TMPDIR", "PWD", "SHLVL",
        "IPX_PROBE_WORKSPACE", "IPX_PROBE_OUTSIDE",
    }
    checks = {
        "私有 HOME": payload.get("home") == "/home/ipx",
        "工作区只读": payload.get("workspace_writable") is False,
        "宿主路径不可见": payload.get("outside_visible") is False,
        "网络已隔离": payload.get("network") is False,
        "PID 命名空间": isinstance(payload.get("pid_count"), int) and payload["pid_count"] <= 8,
        "CPU 限制": payload.get("cpu") == limits.cpu_seconds,
        "内存限制": payload.get("address_space") == expected_memory,
        "进程数限制": payload.get("nproc") == limits.max_processes,
        "环境变量最小化": isinstance(payload.get("env"), list)
        and set(payload["env"]) <= allowed_env,
    }
    failed = [label for label, passed in checks.items() if not passed]
    if failed:
        return IsolationProbe(
            provider="bubblewrap",
            source=f"server:isolation:bubblewrap:{version}:per_process_limits",
            reason="bubblewrap 自检未通过：" + "、".join(failed),
        )
    return IsolationProbe(
        provider="bubblewrap",
        supported=True,
        filesystem=True,
        network=True,
        process=True,
        credentials=True,
        resource_limits=True,
        limits_scope="per_process",
        source=f"server:isolation:bubblewrap:{version}:per_process_limits",
    )

"""Moli CLI 的异步封装：并发限制、超时取消、输出上限与进程清理。

第一版直接调用 ``moli fetch``，不引入 Rust FFI 或 Python 扩展；每个调用都是独立
子进程，异常、超时、取消都会终止对应进程组，避免残留浏览器进程。
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import time
from typing import Any

from services.browser_runtime.schemas import MoliResult

logger = logging.getLogger("ipx.moli_client")


class MoliError(RuntimeError):
    """Moli 执行失败。"""


class MoliUnavailableError(MoliError):
    """Moli 可执行文件不存在或无法启动。"""


class MoliTimeoutError(MoliError):
    """Moli 执行超过预算时间。"""


class MoliOutputTooLargeError(MoliError):
    """stdout/stderr 超过配置上限，进程已终止。"""


class MoliCommandError(MoliError):
    """Moli 以非零退出码结束。"""


async def _read_bounded(stream: asyncio.StreamReader | None, limit: int) -> tuple[bytes, bool]:
    """读取输出；超过 limit 时返回已读内容与 truncated=True。"""
    if stream is None:
        return b"", False
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await stream.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            return b"".join(chunks), True
        chunks.append(chunk)
    return b"".join(chunks), False


class MoliClient:
    def __init__(
        self,
        binary: str = "moli",
        timeout: float = 30.0,
        max_output_bytes: int = 5 * 1024 * 1024,
        max_stderr_bytes: int = 8 * 1024,
        concurrency: int = 4,
    ) -> None:
        self.binary = binary
        self.timeout = float(timeout)
        self.max_output_bytes = max_output_bytes
        self.max_stderr_bytes = max_stderr_bytes
        self.semaphore = asyncio.Semaphore(max(1, concurrency))
        self._version: str | None = None

    async def fetch(
        self,
        url: str,
        *,
        dump: str = "markdown",
        wait: str = "done",
        wait_selector: str | None = None,
        timeout: float | None = None,
        obey_robots: bool = False,
    ) -> MoliResult:
        """执行一次无状态抓取；URL 的安全校验由上层 Fetcher 负责。"""
        args = [self.binary, "fetch", "--dump", dump, "--wait", wait]
        if obey_robots:
            args.append("--obey-robots")
        if wait_selector:
            args.extend(["--wait-selector", wait_selector])
        args.append(url)
        return await self._run(args, url=url, dump=dump, timeout=float(timeout or self.timeout))

    async def version(self) -> str:
        """读取并缓存 Moli 版本，供 BrowserFetchResult.browser_version 使用。"""
        if self._version is None:
            result = await self._run(
                [self.binary, "--version"],
                url="",
                dump="text",
                timeout=min(self.timeout, 15.0),
            )
            first_line = result.content.strip().splitlines()
            self._version = (first_line[0] if first_line else "unknown")[:100]
        return self._version

    async def _run(self, args: list[str], *, url: str, dump: str, timeout: float) -> MoliResult:
        async with self.semaphore:
            started = time.monotonic()
            kwargs: dict[str, Any] = {
                "stdout": asyncio.subprocess.PIPE,
                "stderr": asyncio.subprocess.PIPE,
            }
            if os.name == "posix":
                kwargs["start_new_session"] = True
            try:
                process = await asyncio.create_subprocess_exec(*args, **kwargs)
            except FileNotFoundError as error:
                raise MoliUnavailableError(f"找不到 Moli 可执行文件：{self.binary}") from error
            except OSError as error:
                raise MoliUnavailableError(f"无法启动 Moli：{error}") from error

            stdout_task = asyncio.create_task(_read_bounded(process.stdout, self.max_output_bytes))
            stderr_task = asyncio.create_task(_read_bounded(process.stderr, self.max_stderr_bytes))
            try:
                stdout, stdout_truncated = await asyncio.wait_for(stdout_task, timeout)
                stderr, stderr_truncated = await asyncio.wait_for(stderr_task, timeout)
                return_code = await asyncio.wait_for(process.wait(), timeout)
            except (asyncio.TimeoutError, TimeoutError) as error:
                await self._cancel(process, stdout_task, stderr_task)
                raise MoliTimeoutError(f"Moli 执行超过 {timeout:g} 秒") from error
            except asyncio.CancelledError:
                await self._cancel(process, stdout_task, stderr_task)
                raise

            stderr_text = stderr.decode("utf-8", errors="replace")
            if stdout_truncated or stderr_truncated:
                await self._terminate(process)
                raise MoliOutputTooLargeError(
                    "Moli 输出超过上限"
                    f"（stdout={self.max_output_bytes}, stderr={self.max_stderr_bytes} 字节）"
                )
            if return_code != 0:
                detail = stderr_text.strip()[:300] or "(无错误信息)"
                raise MoliCommandError(f"Moli 退出码 {return_code}：{detail}")
            if stderr_text.strip():
                logger.debug("moli stderr: %s", stderr_text.strip()[:300])
            return MoliResult(
                url=url,
                content=stdout.decode("utf-8", errors="replace"),
                format=dump,
                return_code=return_code,
                stderr=stderr_text,
                duration_seconds=round(time.monotonic() - started, 3),
            )

    @staticmethod
    async def _cancel(
        process: asyncio.subprocess.Process,
        stdout_task: asyncio.Task,
        stderr_task: asyncio.Task,
    ) -> None:
        await MoliClient._terminate(process)
        for task in (stdout_task, stderr_task):
            task.cancel()
        await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)

    @staticmethod
    async def _terminate(process: asyncio.subprocess.Process) -> None:
        if process.returncode is not None:
            return
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.terminate()
        except ProcessLookupError:
            return
        try:
            await asyncio.wait_for(process.wait(), 2)
        except (asyncio.TimeoutError, TimeoutError):
            try:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except ProcessLookupError:
                pass
            await process.wait()

"""有状态浏览器会话管理：每租户独立 profile、端口、进程与 TTL。

``moli serve`` 进程只在 Browser Runtime 内部监听 127.0.0.1，CDP 端口永不直接
暴露到公网；跨租户访问会话在此层被拒绝。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import signal
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from services.browser_runtime.config import BrowserRuntimeConfig
from services.browser_runtime.security import TenantBudgetExceeded, check_tenant_budget

logger = logging.getLogger("ipx.browser_runtime.session")


class StatefulBrowserUnavailable(RuntimeError):
    """有状态浏览器能力未启用。"""


class TenantIsolationError(PermissionError):
    """会话不属于当前租户。"""


@dataclass(slots=True)
class BrowserSession:
    session_id: str
    tenant_id: str
    profile_dir: str
    port: int
    created_at: datetime
    last_used_at: datetime
    process: asyncio.subprocess.Process | None = None


class SessionManager:
    def __init__(self, config: BrowserRuntimeConfig) -> None:
        self.config = config
        self._sessions: dict[str, BrowserSession] = {}
        self._tenant_sessions: dict[str, set[str]] = {}
        self._lock = asyncio.Lock()
        self._next_port = config.serve_port_start

    async def create(self, tenant_id: str, *, profile_id: str | None = None) -> BrowserSession:
        if not self.config.serve_enabled:
            raise StatefulBrowserUnavailable(
                "有状态浏览器未启用：设置 IPX_BROWSER_RUNTIME_SERVE_ENABLED=true"
            )
        allowed, _, retry_after = check_tenant_budget(
            tenant_id, self.config.tenant_budget_per_minute,
        )
        if not allowed:
            raise TenantBudgetExceeded(f"租户浏览器预算耗尽，{retry_after} 秒后重试")

        async with self._lock:
            active = self._tenant_sessions.get(tenant_id, set())
            if len(active) >= self.config.max_sessions_per_tenant:
                raise TenantBudgetExceeded("租户浏览器会话数已达上限")
            digest = hashlib.sha256(
                f"{tenant_id}:{profile_id or ''}".encode("utf-8")
            ).hexdigest()[:16]
            profile_dir = Path(self.config.profile_root) / digest
            profile_dir.mkdir(parents=True, exist_ok=True)
            port = self._allocate_port()
            args = [self.config.binary, *[
                part.format(
                    host=self.config.serve_host,
                    port=port,
                    profile=str(profile_dir),
                )
                for part in self.config.serve_args
            ]]
            kwargs: dict[str, Any] = {
                "stdout": asyncio.subprocess.DEVNULL,
                "stderr": asyncio.subprocess.DEVNULL,
            }
            if os.name == "posix":
                kwargs["start_new_session"] = True
            try:
                process = await asyncio.create_subprocess_exec(*args, **kwargs)
            except FileNotFoundError as error:
                raise StatefulBrowserUnavailable(f"找不到 Moli 可执行文件：{self.config.binary}") from error
            except OSError as error:
                raise StatefulBrowserUnavailable(f"无法启动 moli serve：{error}") from error
            now = datetime.now(timezone.utc)
            session = BrowserSession(
                session_id=str(uuid.uuid4()),
                tenant_id=tenant_id,
                profile_dir=str(profile_dir),
                port=port,
                created_at=now,
                last_used_at=now,
                process=process,
            )
            self._sessions[session.session_id] = session
            self._tenant_sessions.setdefault(tenant_id, set()).add(session.session_id)

        try:
            await self._wait_for_port(port)
        except Exception:
            await self.close(session.session_id)
            raise
        logger.info("browser session created tenant=%s port=%s", tenant_id, port)
        return session

    async def get(self, session_id: str, tenant_id: str) -> BrowserSession:
        async with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError(f"未知浏览器会话：{session_id}")
            if session.tenant_id != tenant_id:
                raise TenantIsolationError("浏览器会话不属于当前租户")
            expires = session.last_used_at + timedelta(seconds=self.config.session_ttl_seconds)
            if datetime.now(timezone.utc) >= expires:
                await self._close_locked(session_id)
                raise KeyError(f"浏览器会话已过期：{session_id}")
            session.last_used_at = datetime.now(timezone.utc)
            return session

    async def close(self, session_id: str) -> bool:
        async with self._lock:
            return await self._close_locked(session_id)

    async def close_expired(self) -> int:
        now = datetime.now(timezone.utc)
        async with self._lock:
            expired = [
                item.session_id for item in self._sessions.values()
                if now - item.last_used_at >= timedelta(seconds=self.config.session_ttl_seconds)
            ]
            for session_id in expired:
                await self._close_locked(session_id)
        return len(expired)

    async def shutdown(self) -> None:
        async with self._lock:
            for session_id in list(self._sessions):
                await self._close_locked(session_id)

    def active_count(self, tenant_id: str | None = None) -> int:
        if tenant_id is not None:
            return len(self._tenant_sessions.get(tenant_id, set()))
        return len(self._sessions)

    def _allocate_port(self) -> int:
        for _ in range(1000):
            candidate = self._next_port
            self._next_port = self.config.serve_port_start + (
                (candidate - self.config.serve_port_start + 1) % 1000
            )
            if not any(item.port == candidate for item in self._sessions.values()):
                return candidate
        raise RuntimeError("没有可用的浏览器端口")

    async def _wait_for_port(self, port: int) -> None:
        for _ in range(50):
            try:
                reader, writer = await asyncio.open_connection(self.config.serve_host, port)
                writer.close()
                await writer.wait_closed()
                return
            except OSError:
                await asyncio.sleep(0.1)
        raise StatefulBrowserUnavailable(f"moli serve 未在 {self.config.serve_host}:{port} 就绪")

    async def _close_locked(self, session_id: str) -> bool:
        session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        self._tenant_sessions.get(session.tenant_id, set()).discard(session_id)
        if session.process is not None:
            await self._terminate(session.process)
        return True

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

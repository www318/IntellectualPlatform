"""在线设备表与请求分发。

连接只存在于持有该 WebSocket 的进程内，所以 gateway 必须以**单实例**部署
（或对设备连接做粘性路由）。多实例广播不在这一版范围内——这里把约束写在
代码里，而不是让调用方在"设备明明在线却提示离线"里猜。
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from services.device_gateway import protocol

logger = logging.getLogger("ipx.device_gateway.registry")

#: 单次本地调用的默认等待上限。
DEFAULT_TIMEOUT_MS = 30_000


class DeviceUnavailable(RuntimeError):
    """没有在线且被授权的设备提供该工具。"""


class DeviceTimeout(TimeoutError):
    """设备在期限内没有回结果。"""


class DeviceFailed(RuntimeError):
    """设备执行失败（含本地权限拒绝）。"""


@dataclass
class DeviceSession:
    device_id: str
    tenant_id: str
    workspace: str
    platform: str
    capabilities: set[str]
    send: Callable[[dict[str, Any]], Awaitable[None]]
    #: 管理员吊销设备时用来把连接关掉；测试替身可以不提供。
    close: Callable[[], Awaitable[None]] | None = None
    pending: dict[str, asyncio.Future] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.tenant_id}:{self.device_id}"

    def describe(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "tenant_id": self.tenant_id,
            "platform": self.platform,
            "workspace": self.workspace,
            "capabilities": sorted(self.capabilities),
            "pending": len(self.pending),
        }

    def fail_pending(self, reason: str) -> None:
        for future in self.pending.values():
            if not future.done():
                future.set_exception(DeviceUnavailable(reason))
        self.pending.clear()


class DeviceRegistry:
    """进程内的在线设备表。测试可以直接构造它，不必起 WebSocket。"""

    def __init__(self) -> None:
        self._sessions: dict[str, DeviceSession] = {}

    def register(self, session: DeviceSession) -> DeviceSession:
        previous = self._sessions.pop(session.key, None)
        if previous is not None:
            # 同一台设备重连：旧连接的等待请求立即失败，避免挂到下个超时。
            previous.fail_pending("device reconnected")
        self._sessions[session.key] = session
        return session

    def unregister(self, session: DeviceSession) -> None:
        current = self._sessions.get(session.key)
        if current is session:
            self._sessions.pop(session.key, None)
        session.fail_pending("device disconnected")

    def online(self, tenant_id: str) -> list[DeviceSession]:
        return [item for item in self._sessions.values() if item.tenant_id == tenant_id]

    def online_all(self) -> list[DeviceSession]:
        return list(self._sessions.values())

    async def disconnect(self, tenant_id: str, device_id: str) -> bool:
        """管理员吊销设备：摘出在线表并关掉连接，返回是否真的在线。

        只改 ``devices.status`` 不会让已建立的 WebSocket 失效，所以在吊销路径上
        必须显式调用这里；等待中的调用会立刻失败，不会继续挂到超时。
        """
        session = self._sessions.pop(f"{tenant_id}:{device_id}", None)
        if session is None:
            return False
        session.fail_pending("device was revoked")
        if session.close is not None:
            try:
                await session.close()
            except Exception:  # 连接可能已经断了，这不影响吊销结果
                logger.exception("could not close the socket of device %s", device_id)
        return True

    def pick(self, tenant_id: str, tool_name: str) -> DeviceSession | None:
        candidates = [
            item for item in self.online(tenant_id)
            if tool_name in item.capabilities
        ]
        if not candidates:
            return None
        # 多台可用时优先负载最轻的那台，避免总压在同一个连接上。
        return min(candidates, key=lambda item: len(item.pending))

    async def invoke(self, tenant_id: str, tool_name: str, arguments: dict[str, Any],
                     timeout_ms: int = DEFAULT_TIMEOUT_MS,
                     session: DeviceSession | None = None,
                     route: dict[str, Any] | None = None,
                     execution_context: dict[str, Any] | None = None) -> dict[str, Any]:
        session = session or self.pick(tenant_id, tool_name)
        if session is None:
            raise DeviceUnavailable(f"no online device provides {tool_name}")
        if tool_name not in session.capabilities:
            # 调用方可以指定会话，但能力校验不能因此被跳过。
            raise DeviceUnavailable(
                f"device {session.device_id} is not authorised for {tool_name}"
            )

        request_id = uuid.uuid4().hex
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        session.pending[request_id] = future
        try:
            try:
                frame = {
                    "type": protocol.INVOKE,
                    "request_id": request_id,
                    "tool": tool_name,
                    "arguments": arguments,
                    "deadline_ms": timeout_ms,
                }
                if route:
                    # 目录工具：服务端保存的 (device, service, remote, revision)
                    # 原样转给设备；网关不解释，也不允许设备用别的身份执行。
                    frame["route"] = route
                if execution_context:
                    frame["execution_context"] = execution_context
                await session.send(frame)
            except Exception as error:  # 连接刚断：让调用方立刻失败，不等到超时
                raise DeviceUnavailable(
                    f"could not reach device {session.device_id}: {error}"
                ) from error
            try:
                return await asyncio.wait_for(future, timeout_ms / 1000)
            except asyncio.TimeoutError as error:
                raise DeviceTimeout(
                    f"device {session.device_id} did not answer {tool_name} within {timeout_ms}ms"
                ) from error
        finally:
            session.pending.pop(request_id, None)

    def deliver(self, session: DeviceSession, request_id: str, frame: dict[str, Any]) -> bool:
        """把设备的 result 帧交给等待者；未知 request_id 返回 False。"""
        future = session.pending.get(request_id)
        if future is None or future.done():
            return False
        if frame.get("ok"):
            future.set_result(frame.get("result"))
        else:
            future.set_exception(
                DeviceFailed(str(frame.get("error") or "device execution failed"))
            )
        return True


#: 进程级单例；server 与测试共用同一份实现。
registry = DeviceRegistry()

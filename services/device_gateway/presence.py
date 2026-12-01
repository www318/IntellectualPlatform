"""多副本在线表：哪台设备连在哪个网关实例上（可选）。

单副本时连接就在本进程，不需要共享状态。`--scale device-gateway=N` 之后，设备只
连在某一个副本上，而一次调用可能落在另一个副本上，于是需要一个共享的
「设备 → 实例」映射，让收到调用的副本把帧转发给持有连接的副本。

用 Redis 而不是数据库，是因为它已经在栈里（`IPX_REDIS_URL`），并且自带 TTL：
副本被 kill 后最多一个 TTL 周期，登记自然过期，不会留下指向死实例的条目。

两条刻意的取舍：

* **只登记，不做一致性哈希**。一个租户的设备只有几台，按前缀 SCAN 足够便宜，
  也不必让 API 侧跟着实现同一个哈希函数。
* **Redis 故障时退化为单副本行为**。看不到远端设备就不转发，本地调用照常进行；
  宁可多报一次"设备离线"，也不要因为共享状态挂了把所有本地调用一起拖死。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
from typing import Any

logger = logging.getLogger("ipx.device_gateway.presence")

#: 登记有效期；续期周期取三分之一，掉一次续期不会立刻失效。
TTL_SECONDS = 45
RENEW_SECONDS = 15
KEY_PREFIX = "ipx:devgw"


def default_advertise(port: int) -> str:
    """本实例在容器网络里可被其它副本访问的地址。

    容器里的 ``gethostname()`` 通常是容器 ID，DNS 解析不了；解析出的 IP 在同一
    docker 网络内才是可达的。部署到 k8s 时应显式给 ``IPX_DEVICE_GATEWAY_ADVERTISE``
    （pod IP 或固定服务名）。
    """
    try:
        host = socket.gethostbyname(socket.gethostname())
    except OSError:
        host = socket.gethostname()
    return f"http://{host}:{port}"


def advertise_from_env(port: int) -> str:
    return (os.getenv("IPX_DEVICE_GATEWAY_ADVERTISE", "").strip()
            or default_advertise(port))


class Presence:
    """Redis 里的 ``ipx:devgw:{tenant}:{device} -> {instance, capabilities}``。

    ``client`` 只为测试注入；生产路径按 ``redis_url`` 自建连接。
    """

    def __init__(self, redis_url: str = "", advertise: str = "", client: Any = None) -> None:
        self.advertise = advertise
        self._client = client
        if self._client is not None:
            return
        if not redis_url:
            return
        if not advertise:
            logger.warning(
                "device presence needs IPX_DEVICE_GATEWAY_ADVERTISE when several "
                "gateways share a Redis; running as a single instance"
            )
            return
        try:
            import redis.asyncio as redis_async

            self._client = redis_async.Redis.from_url(
                redis_url, decode_responses=True,
                socket_timeout=1.5, socket_connect_timeout=1.5,
            )
        except Exception:  # 装不上驱动或地址写错都不该拦住网关启动
            logger.exception("could not create the presence client; running single-instance")

    @property
    def enabled(self) -> bool:
        return self._client is not None

    @staticmethod
    def key(tenant_id: str, device_id: str) -> str:
        return f"{KEY_PREFIX}:{tenant_id}:{device_id}"

    async def claim(self, tenant_id: str, device_id: str, capabilities: list[str] | set[str]) -> None:
        """登记（并续期）本实例持有这台设备。"""
        if self._client is None:
            return
        payload = json.dumps({
            "instance": self.advertise,
            "capabilities": sorted(str(item) for item in capabilities),
        })
        try:
            await self._client.set(self.key(tenant_id, device_id), payload, ex=TTL_SECONDS)
        except Exception as error:  # noqa: BLE001 - 共享状态故障不影响本机调用
            logger.warning("could not refresh presence for %s: %s", device_id, error)

    async def release(self, tenant_id: str, device_id: str) -> None:
        if self._client is None:
            return
        try:
            await self._client.delete(self.key(tenant_id, device_id))
        except Exception as error:  # noqa: BLE001
            logger.warning("could not clear presence for %s: %s", device_id, error)

    async def owner(self, tenant_id: str, device_id: str) -> str | None:
        """设备连在哪个实例上；连在此实例或查不到时返回 None。"""
        if self._client is None:
            return None
        try:
            raw = await self._client.get(self.key(tenant_id, device_id))
        except Exception as error:  # noqa: BLE001
            logger.warning("could not read presence for %s: %s", device_id, error)
            return None
        entry = self._decode(raw)
        if entry is None:
            return None
        instance = str(entry.get("instance") or "")
        if not instance or instance == self.advertise:
            return None
        return instance

    async def entries(self, tenant_id: str) -> list[dict]:
        """该租户在所有副本上的在线设备（含本实例）。"""
        if self._client is None:
            return []
        found: list[dict] = []
        try:
            async for key in self._client.scan_iter(match=f"{KEY_PREFIX}:{tenant_id}:*"):
                entry = self._decode(await self._client.get(key))
                if entry is None:
                    continue
                found.append({"device_id": str(key).rsplit(":", 1)[-1], **entry})
        except Exception as error:  # noqa: BLE001
            logger.warning("could not scan presence for tenant %s: %s", tenant_id, error)
            return []
        return sorted(found, key=lambda item: item["device_id"])

    async def candidates(self, tenant_id: str, tool_name: str) -> list[tuple[str, str]]:
        """能执行某工具的远端设备：``[(device_id, instance_url)]``。

        只返回连在**别的**实例上的设备——本机的设备由 registry 先处理。
        """
        return [
            (item["device_id"], str(item["instance"]))
            for item in await self.entries(tenant_id)
            if item.get("instance")
            and item["instance"] != self.advertise
            and tool_name in (item.get("capabilities") or [])
        ]

    async def keep_alive(self, tenant_id: str, device_id: str,
                         capabilities: list[str] | set[str]) -> None:
        """连接存活期间周期性续期；cancel 掉这个任务即停止。"""
        if self._client is None:
            return
        while True:
            await asyncio.sleep(RENEW_SECONDS)
            await self.claim(tenant_id, device_id, capabilities)

    async def close(self) -> None:
        if self._client is None:
            return
        try:
            await self._client.aclose()
        except Exception:  # noqa: BLE001
            logger.debug("could not close the presence client", exc_info=True)

    @staticmethod
    def _decode(raw: Any) -> dict | None:
        if not raw:
            return None
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return value if isinstance(value, dict) else None

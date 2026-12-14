"""恢复租约：判定、续租、心跳与工具调用期间的租约包裹（拆分方案 PR 3）。

``execute_agent_run`` 原来用四个闭包实现这些行为；状态放进对象后，``emit`` 与
步骤执行器显式依赖同一个租约，不再靠闭包的晚绑定。行为逐字保留：

* 没有 ``resume_owner`` 时是一个空操作租约（``holds`` 恒真、``wrap`` 直接透传）；
* 续租自带一条短连接，按 ``RESUME_HEARTBEAT_SECONDS`` 节流，``force`` 跳过节流；
* 续租失败（行数 0）只置 ``lost`` 并记一条 warning，不在工具步骤里抛错——让工具
  正常返回并写进幂等账本，由调用方在本轮结束后统一停止。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable

from services.agent_runtime.run.helpers import RESUME_HEARTBEAT_SECONDS, RESUME_LEASE


class ResumeLeaseLost(RuntimeError):
    """这次续跑的租约已被看门狗接管：旧执行者必须停止写入。"""


class RunLease:
    def __init__(self, *, tenant_id: str, run_id: str, owner: str | None, generation: int):
        self._tenant_id = tenant_id
        self._run_id = run_id
        self._owner = str(owner or "")
        self._generation = int(generation or 0)
        self._state = {"ts": 0.0, "lost": False}

    @property
    def owner(self) -> str:
        return self._owner

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def lost(self) -> bool:
        return bool(self._state["lost"])

    def holds(self, connection) -> bool:
        """是否仍持有这次恢复的租约（owner + generation 都必须匹配）。"""
        if not self._owner:
            return True
        row = connection.execute(
            "SELECT 1 FROM agent_runs WHERE id=? AND tenant_id=? AND resume_owner=? AND lease_generation=?",
            (self._run_id, self._tenant_id, self._owner, self._generation),
        ).fetchone()
        return row is not None

    async def renew(self, force: bool = False) -> None:
        if not self._owner or self._state["lost"]:
            return
        now_ts = asyncio.get_running_loop().time()
        if not force and now_ts - self._state["ts"] < RESUME_HEARTBEAT_SECONDS:
            return
        self._state["ts"] = now_ts
        from services.api.database import connect

        side = connect(self._tenant_id)
        try:
            renewed = side.execute(
                "UPDATE agent_runs SET resume_lease_expires_at=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND resume_owner=? AND lease_generation=? AND status='running'",
                (
                    datetime.now(UTC) + RESUME_LEASE, self._run_id, self._tenant_id,
                    self._owner, self._generation,
                ),
            ).rowcount
            side.commit()
        finally:
            side.close()
        if not renewed:
            self._state["lost"] = True
            logging.getLogger("ipx.agent").warning(
                "resume lease for run %s was taken over (owner=%s gen=%s); stopping writes",
                self._run_id, self._owner, self._generation,
            )

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(RESUME_HEARTBEAT_SECONDS)
            await self.renew(force=True)

    def wrap(self, inner: Callable[[Any, Any], Awaitable[Any]]) -> Callable[[Any, Any], Awaitable[Any]]:
        """包住一个步骤执行器：调用期间持续续租，结束后停心跳。"""

        async def execute(step, arguments):
            if not self._owner:
                return await inner(step, arguments)
            await self.renew(force=True)
            beat = asyncio.create_task(self._heartbeat())
            try:
                result = await inner(step, arguments)
            finally:
                beat.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await beat
            return result

        return execute

"""A2A 任务事件的持久化与重放。

协议事件流不能只活在某个进程的内存里：任务提交到实例 A，客户端随后连到实例 B
或者服务重启，中间事件就找不回来了。因此协议事件（任务快照、状态更新、Artifact
分片、消息）在发给 SDK 事件队列的同时落进 ``a2a_task_events``，它就是事件流的
唯一真相来源。

恢复订阅按序号进行：客户端带上最后消费的序号，服务端把之后的全部事件按序重放。
序号由任务行上的计数器原子分配，所以并发写入不会撞号，也不会出现「序号 7 在
序号 6 之前到达」的乱序。

跨副本推送这一层故意做成「读数据库」而不是内存广播：任何实例都能用同一个序号
恢复同一条流，代价是每个订阅一个轻量的轮询查询（走 ``(tenant_id, task_id,
sequence)`` 索引）。需要更低延迟时可以在此之上叠加 LISTEN/NOTIFY，而不必改变
存储模型。
"""
from __future__ import annotations

import asyncio
from typing import Any

from a2a.types.a2a_pb2 import (
    Message,
    Task,
    TaskArtifactUpdateEvent,
    TaskStatusUpdateEvent,
)
from google.protobuf.json_format import MessageToDict

from services.a2a.server import tasks

#: 协议事件类型。审计事件（``state.*``、``authorization.checked`` 等）用别的名字，
#: 两者共用一张表但互不混淆。
PROTOCOL_EVENT_TYPES = {
    Task: "protocol.task",
    TaskStatusUpdateEvent: "protocol.status_update",
    TaskArtifactUpdateEvent: "protocol.artifact_update",
    Message: "protocol.message",
}

#: 恢复订阅的轮询间隔。跨副本恢复靠读库，延迟由它决定。
POLL_INTERVAL_SECONDS = 0.5

#: 单次重放最多返回的事件数，避免一次查询把长任务的历史全拉出来。
MAX_REPLAY_BATCH = 500


def protocol_event_type(event: Any) -> str | None:
    for kind, name in PROTOCOL_EVENT_TYPES.items():
        if isinstance(event, kind):
            return name
    return None


class EventJournal:
    """把协议事件写进 ``a2a_task_events``。

    写不进去不能静默：事件流丢一条，客户端恢复时就会看到状态跳变。因此写入失败
    直接抛错，让任务失败而不是产出一条残缺的事件流。
    """

    def __init__(self, connect, *, tenant_id: str, task_id: str) -> None:
        self._connect = connect
        self._tenant_id = tenant_id
        self._task_id = task_id
        self._db = None

    def __enter__(self) -> "EventJournal":
        self._db = self._connect(self._tenant_id)
        return self

    def __exit__(self, *_exc) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    def record(self, event: Any) -> int | None:
        """记录一个协议事件，返回它的序号；不是协议事件则返回 None。"""
        event_type = protocol_event_type(event)
        if event_type is None:
            return None
        if self._db is None:
            raise RuntimeError("事件日志未打开")
        payload = MessageToDict(event)
        sequence = tasks.append_event(
            self._db, tenant_id=self._tenant_id, task_id=self._task_id,
            event_type=event_type, payload=payload,
        )
        self._db.commit()
        return sequence


class JournalingEventQueue:
    """在 SDK 事件队列前面加一层持久化。

    只实现 ``enqueue_event``：``TaskUpdater`` 与执行器只用这一个方法，SDK 自己的
    活跃任务注册表持有的是原始队列，不受影响。
    """

    def __init__(self, inner, journal: EventJournal) -> None:
        self._inner = inner
        self._journal = journal

    async def enqueue_event(self, event: Any) -> None:
        self._journal.record(event)
        await self._inner.enqueue_event(event)


def replay(db, *, tenant_id: str, task_id: str, after: int) -> list[dict[str, Any]]:
    """返回序号大于 ``after`` 的事件，按序号升序。"""
    rows = db.execute(
        "SELECT sequence, event_type, payload, created_at FROM a2a_task_events "
        "WHERE tenant_id=? AND task_id=? AND sequence>? ORDER BY sequence LIMIT ?",
        (tenant_id, task_id, after, MAX_REPLAY_BATCH),
    ).fetchall()
    return [
        {
            "sequence": int(row["sequence"]),
            "eventType": row["event_type"],
            "payload": tasks._json(row["payload"]),
            "createdAt": row["created_at"].isoformat() if row["created_at"] else None,
        }
        for row in rows
    ]


def last_sequence(db, *, tenant_id: str, task_id: str) -> int:
    row = db.execute(
        "SELECT event_sequence FROM a2a_tasks WHERE tenant_id=? AND id=?",
        (tenant_id, task_id),
    ).fetchone()
    return int(row["event_sequence"]) if row else 0


async def follow(
    connect,
    *,
    tenant_id: str,
    task_id: str,
    after: int,
    poll_interval: float = POLL_INTERVAL_SECONDS,
    idle_timeout: float = 600.0,
):
    """持续产出新事件，直到任务进入终态并且所有事件都已交付。

    终态判断来自 ``a2a_tasks.state``：协议上完成、内部状态机还在 running 的悬挂
    任务不会让订阅无限期挂着。
    """
    cursor = after
    idle = 0.0
    while True:
        db = connect(tenant_id)
        try:
            events = replay(db, tenant_id=tenant_id, task_id=task_id, after=cursor)
            task = tasks.get_task(db, tenant_id, task_id)
        finally:
            db.close()
        if events:
            idle = 0.0
            for event in events:
                cursor = event["sequence"]
                yield event
        terminal = task is not None and task["state"] in tasks.TERMINAL_STATES
        if terminal and not events:
            return
        if not events:
            idle += poll_interval
            if idle >= idle_timeout:
                return
        await asyncio.sleep(poll_interval)

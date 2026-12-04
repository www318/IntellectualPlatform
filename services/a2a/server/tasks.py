"""A2A 任务持久化、IPX 状态机与审计序列。

官方 SDK 通过 ``TaskStore`` 持久化协议 Task；IPX 自己的生命周期比协议状态更细：
协议只有 submitted / working / completed 等几个状态，而授权重新检查需要
「已认证 → 已过信任 → 已入队 → 领取前复核 → 执行中」这样的中间节点，撤销也必须
是一个独立状态而不是笼统的失败。两者共存于同一行：``protocol_*`` 列是协议真相，
``state`` 列是 IPX 真相。

每一次状态迁移都写 ``a2a_task_events``：审计要能回答「这个任务为什么停在这里」，
流式重连也要能按序号去重。
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from a2a.server.context import ServerCallContext
from a2a.server.tasks.task_store import TaskStore
from a2a.types.a2a_pb2 import ListTasksRequest, ListTasksResponse, Task, TaskState
from a2a.utils import constants
from a2a.utils.errors import UnsupportedOperationError
from a2a.utils.task import (
    ListTasksCursor,
    decode_list_tasks_cursor,
    encode_list_tasks_cursor,
)
from google.protobuf.json_format import MessageToDict, ParseDict

from services.a2a.server import config

#: IPX 生命周期状态。终态不可再迁移。
STATES = (
    "submitted", "authenticated", "trust_checked", "queued", "execution_check", "running", "paused",
    "completed", "failed", "canceled", "rejected", "revoked",
)
TERMINAL_STATES = frozenset({"completed", "failed", "canceled", "rejected", "revoked"})
ACTIVE_STATES = frozenset({
    "submitted", "authenticated", "trust_checked", "queued", "execution_check", "running", "paused",
})

#: 允许的状态迁移。任何不在表里的迁移都是实现错误，必须显式失败，
#: 而不是让状态被随手改写。
#:
#: ``execution_check`` 出现在每个活跃状态的下游：任务恢复执行（对已有任务再次
#: 发消息、或从暂停恢复）时必须重新过一次授权，而不是沿用上次的结果。
TRANSITIONS: dict[str, frozenset[str]] = {
    "submitted": frozenset({"authenticated", "execution_check", "rejected", "revoked"}),
    "authenticated": frozenset({"trust_checked", "execution_check", "rejected", "revoked"}),
    "trust_checked": frozenset({"queued", "execution_check", "rejected", "revoked"}),
    "queued": frozenset({"execution_check", "rejected", "revoked", "canceled"}),
    "execution_check": frozenset({"running", "rejected", "revoked", "canceled"}),
    "running": frozenset({"completed", "failed", "canceled", "revoked", "paused", "execution_check"}),
    "paused": frozenset({"execution_check", "failed", "canceled", "revoked"}),
}

#: 协议终态 → IPX 终态。协议状态由 SDK 写入，IPX 状态必须跟着收敛，
#: 否则会出现「协议上已完成、内部还在 running」的悬挂任务。
PROTOCOL_TERMINAL_MAP = {
    TaskState.TASK_STATE_COMPLETED: "completed",
    TaskState.TASK_STATE_FAILED: "failed",
    TaskState.TASK_STATE_CANCELED: "canceled",
    TaskState.TASK_STATE_REJECTED: "rejected",
}


class TaskStateError(RuntimeError):
    """非法的状态迁移或任务归属冲突。"""


def _json(value: Any) -> Any:
    if isinstance(value, (str, bytes)):
        return json.loads(value)
    return value


def ensure_task(
    db,
    *,
    tenant_id: str,
    task_id: str,
    context_id: str,
    organization_id: str,
    external_agent_id: str | None,
    skill_id: str,
    data_classification: str,
    idempotency_key: str,
    request_nonce: str,
    correlation_id: str,
) -> dict[str, Any]:
    """幂等地建立任务行。

    任务 id 由幂等键派生，因此并发提交会落到同一行：先到者插入，后到者读到
    已存在的行。归属不一致（同一个 id 被另一个组织占用）必须显式失败。
    """
    db.execute(
        "INSERT INTO a2a_tasks(id,tenant_id,organization_id,external_agent_id,context_id,state,"
        "skill_id,data_classification,idempotency_key,request_nonce,correlation_id) "
        "VALUES(?,?,?,?,?,'submitted',?,?,?,?,?) ON CONFLICT (id) DO NOTHING",
        (
            task_id, tenant_id, organization_id, external_agent_id, context_id,
            skill_id, data_classification, idempotency_key, request_nonce, correlation_id,
        ),
    )
    db.commit()
    row = get_task(db, tenant_id, task_id)
    if row is None:
        raise TaskStateError("任务创建失败")
    if row["organization_id"] != organization_id:
        raise TaskStateError("任务 id 已被另一个组织占用")
    return row


def get_task(db, tenant_id: str, task_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM a2a_tasks WHERE tenant_id=? AND id=?", (tenant_id, task_id)
    ).fetchone()
    return dict(row) if row else None


def transition(
    db,
    *,
    tenant_id: str,
    task_id: str,
    state: str,
    reason: str = "",
    internal_run_id: str | None = None,
    trust_policy_id: str | None = None,
) -> dict[str, Any]:
    """迁移状态并留痕。非法迁移直接报错，不做「尽力而为」的写入。"""
    if state not in STATES:
        raise TaskStateError(f"未知状态：{state}")
    current = get_task(db, tenant_id, task_id)
    if current is None:
        raise TaskStateError("任务不存在")
    if current["state"] == state:
        return current
    allowed = TRANSITIONS.get(current["state"], frozenset())
    if state not in allowed:
        raise TaskStateError(f"不允许的状态迁移：{current['state']} → {state}")
    terminal_reason = reason if state in TERMINAL_STATES else current["terminal_reason"]
    db.execute(
        "UPDATE a2a_tasks SET state=?, terminal_reason=?, "
        "internal_run_id=COALESCE(?, internal_run_id), "
        "trust_policy_id=COALESCE(?, trust_policy_id), updated_at=now() "
        "WHERE tenant_id=? AND id=?",
        (state, terminal_reason, internal_run_id, trust_policy_id, tenant_id, task_id),
    )
    append_event(
        db, tenant_id=tenant_id, task_id=task_id,
        event_type=f"state.{state}",
        payload={"from": current["state"], "to": state, "reason": reason},
    )
    db.commit()
    return get_task(db, tenant_id, task_id)  # type: ignore[return-value]


def seed_protocol_task(db, *, tenant_id: str, task_id: str, context_id: str) -> None:
    """为刚建立的任务写入初始协议状态。

    幂等键派生出固定的任务 id，因此重复提交会命中同一个协议任务。SDK 在
    ``message.taskId`` 存在时要求任务已经在库里，所以初始状态必须在交给 SDK
    之前写好；已经写过就不再覆盖，避免把执行中的状态重置回 submitted。
    """
    task = Task(id=task_id, context_id=context_id)
    task.status.state = TaskState.TASK_STATE_SUBMITTED
    task.status.timestamp.FromDatetime(datetime.now(UTC))
    db.execute(
        "UPDATE a2a_tasks SET protocol_task=?, protocol_state=?, context_id=?, updated_at=now() "
        "WHERE tenant_id=? AND id=? AND protocol_task = '{}'::jsonb",
        (MessageToDict(task), TaskState.Name(TaskState.TASK_STATE_SUBMITTED), context_id,
         tenant_id, task_id),
    )
    db.commit()


def attach_run(db, *, tenant_id: str, task_id: str, internal_run_id: str) -> None:
    """把内部 Run 记到任务上。

    映射是审计的核心问题：「这次跨组织调用在 IPX 内部跑的是哪一次 Run」。
    单独一个函数而不是塞进 ``transition``，因为它不改变状态。
    """
    db.execute(
        "UPDATE a2a_tasks SET internal_run_id=?, updated_at=now() WHERE tenant_id=? AND id=?",
        (internal_run_id, tenant_id, task_id),
    )
    append_event(
        db, tenant_id=tenant_id, task_id=task_id, event_type="run.attached",
        payload={"internal_run_id": internal_run_id},
    )
    db.commit()


def append_event(db, *, tenant_id: str, task_id: str, event_type: str, payload: dict[str, Any]) -> int:
    """追加一条审计事件，返回它的序号。

    序号由任务行上的计数器原子分配，因此并发写入不会撞号；``(task_id, sequence)``
    唯一约束是最后一道防线。
    """
    row = db.execute(
        "UPDATE a2a_tasks SET event_sequence=event_sequence+1 WHERE tenant_id=? AND id=? "
        "RETURNING event_sequence",
        (tenant_id, task_id),
    ).fetchone()
    if row is None:
        raise TaskStateError("任务不存在")
    sequence = int(row["event_sequence"])
    db.execute(
        "INSERT INTO a2a_task_events(id,tenant_id,task_id,sequence,event_type,payload) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT (task_id, sequence) DO NOTHING",
        (str(uuid.uuid4()), tenant_id, task_id, sequence, event_type, payload),
    )
    return sequence


def list_events(db, *, tenant_id: str, task_id: str, after: int = 0) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT sequence, event_type, payload, created_at FROM a2a_task_events "
        "WHERE tenant_id=? AND task_id=? AND sequence>? ORDER BY sequence",
        (tenant_id, task_id, after),
    ).fetchall()
    return [{**dict(row), "payload": _json(row["payload"])} for row in rows]


def active_count(db, *, tenant_id: str, organization_id: str) -> int:
    states = ", ".join("?" for _ in sorted(ACTIVE_STATES))
    row = db.execute(
        "SELECT COUNT(*) AS total FROM a2a_tasks WHERE tenant_id=? AND organization_id=? "
        f"AND state IN ({states})",
        (tenant_id, organization_id, *sorted(ACTIVE_STATES)),
    ).fetchone()
    return int(row["total"] or 0)


def daily_count(db, *, tenant_id: str, organization_id: str) -> int:
    row = db.execute(
        "SELECT COUNT(*) AS total FROM a2a_tasks WHERE tenant_id=? AND organization_id=? "
        "AND created_at >= date_trunc('day', now())",
        (tenant_id, organization_id),
    ).fetchone()
    return int(row["total"] or 0)


#: 撤销后的处理模式。未知取值一律退回最保守的 safe_stop：策略里写错一个词，
#: 不应该让撤销变成「没人处理」。
REVOCATION_MODES = ("immediate", "safe_stop")
DEFAULT_REVOCATION_MODE = "safe_stop"


def limits_of(policy: dict[str, Any] | None) -> dict[str, Any]:
    """信任策略里的限额，缺省值取跨组织执行的保守档。"""
    limits = (policy or {}).get("limits") or {}
    if isinstance(limits, (str, bytes)):
        limits = json.loads(limits)
    mode = str(limits.get("revocationMode") or DEFAULT_REVOCATION_MODE).strip().lower()
    return {
        "max_concurrent_tasks": int(limits.get("maxConcurrentTasks") or config.DEFAULT_MAX_CONCURRENT_TASKS),
        "max_daily_tasks": int(limits.get("maxDailyTasks") or config.DEFAULT_MAX_DAILY_TASKS),
        "max_risk_level": str(limits.get("maxRiskLevel") or "MEDIUM").upper(),
        "permission_mode": str(limits.get("permissionMode") or "default").lower(),
        "exclude_approval_required": bool(limits.get("excludeApprovalRequired", False)),
        "revocation_mode": mode if mode in REVOCATION_MODES else DEFAULT_REVOCATION_MODE,
    }


class IpxTaskStore(TaskStore):
    """官方 ``TaskStore`` 的 PostgreSQL 实现。

    读操作按调用方的组织隔离：别的组织的任务 id 在这里等同于不存在，
    跨租户与跨组织都不会因为猜到 id 而泄露任务。
    """

    def __init__(self, connect) -> None:
        self._connect = connect

    async def save(self, task: Task, context: ServerCallContext) -> None:
        tenant_id, organization_id = _scope(context)
        payload = MessageToDict(task, preserving_proto_field_name=False)
        db = self._connect(tenant_id)
        try:
            existing = db.execute(
                "SELECT protocol_state, protocol_task FROM a2a_tasks WHERE tenant_id=? AND id=?",
                (tenant_id, task.id),
            ).fetchone()
            if existing is None:
                raise TaskStateError("任务未登记，拒绝写入协议状态")
            previous = _json(existing["protocol_task"]) or {}
            state_name = TaskState.Name(task.status.state)
            db.execute(
                "UPDATE a2a_tasks SET protocol_state=?, protocol_task=?, updated_at=now() "
                "WHERE tenant_id=? AND id=? AND organization_id=?",
                (state_name, payload, tenant_id, task.id, organization_id),
            )
            if _protocol_changed(previous, payload):
                append_event(
                    db, tenant_id=tenant_id, task_id=task.id,
                    event_type="protocol.status",
                    payload={
                        "state": state_name,
                        "artifacts": len(payload.get("artifacts") or []),
                        "history": len(payload.get("history") or []),
                    },
                )
            mapped = PROTOCOL_TERMINAL_MAP.get(task.status.state)
            if mapped:
                current = get_task(db, tenant_id, task.id)
                if current and current["state"] in ACTIVE_STATES:
                    # 协议已经终结：IPX 状态必须收敛，否则任务会停在 running。
                    allowed = TRANSITIONS.get(current["state"], frozenset())
                    if mapped in allowed:
                        db.execute(
                            "UPDATE a2a_tasks SET state=?, terminal_reason=?, updated_at=now() "
                            "WHERE tenant_id=? AND id=?",
                            (mapped, current["terminal_reason"] or f"protocol:{state_name}", tenant_id, task.id),
                        )
                        append_event(
                            db, tenant_id=tenant_id, task_id=task.id,
                            event_type=f"state.{mapped}",
                            payload={"from": current["state"], "to": mapped, "reason": f"protocol:{state_name}"},
                        )
            db.commit()
        finally:
            db.close()

    async def get(self, task_id: str, context: ServerCallContext) -> Task | None:
        tenant_id, organization_id = _scope(context)
        db = self._connect(tenant_id)
        try:
            row = db.execute(
                "SELECT protocol_task FROM a2a_tasks WHERE tenant_id=? AND id=? AND organization_id=?",
                (tenant_id, task_id, organization_id),
            ).fetchone()
        finally:
            db.close()
        if row is None:
            return None
        payload = _json(row["protocol_task"])
        if not payload:
            # 任务行已由网关建立，但协议任务还没写过：对 SDK 来说这就是新任务。
            # 返回空 Task 会让 SDK 以为任务存在但没有状态，后续状态更新会失败。
            return None
        return _to_task(payload)

    async def list(self, params: ListTasksRequest, context: ServerCallContext) -> ListTasksResponse:
        tenant_id, organization_id = _scope(context)
        page_size = params.page_size or constants.DEFAULT_LIST_TASKS_PAGE_SIZE
        page_size = max(1, min(int(page_size), constants.MAX_LIST_TASKS_PAGE_SIZE))
        sql = ["SELECT id, protocol_task, updated_at FROM a2a_tasks WHERE tenant_id=? AND organization_id=?"]
        args: list[Any] = [tenant_id, organization_id]
        if params.context_id:
            sql.append("AND context_id=?")
            args.append(params.context_id)
        if params.status:
            sql.append("AND protocol_state=?")
            args.append(TaskState.Name(params.status))
        if params.HasField("status_timestamp_after"):
            sql.append("AND updated_at > ?")
            args.append(params.status_timestamp_after.ToDatetime())
        cursor = decode_list_tasks_cursor(params.page_token) if params.page_token else None
        if cursor is not None:
            sql.append("AND (updated_at, id) < (?, ?)")
            args.extend([_from_ns(cursor.timestamp_ns), cursor.task_id])
        sql.append("ORDER BY updated_at DESC, id DESC LIMIT ?")
        args.append(page_size + 1)
        db = self._connect(tenant_id)
        try:
            rows = db.execute(" ".join(sql), args).fetchall()
            total = db.execute(
                "SELECT COUNT(*) AS total FROM a2a_tasks WHERE tenant_id=? AND organization_id=?",
                (tenant_id, organization_id),
            ).fetchone()
        finally:
            db.close()
        has_more = len(rows) > page_size
        rows = rows[:page_size]
        response = ListTasksResponse(
            tasks=[_to_task(_json(row["protocol_task"])) for row in rows],
            page_size=page_size,
            total_size=int(total["total"] or 0),
        )
        if has_more and rows:
            last = rows[-1]
            response.next_page_token = encode_list_tasks_cursor(
                ListTasksCursor(timestamp_ns=_to_ns(last["updated_at"]), task_id=last["id"])
            )
        return response

    async def delete(self, task_id: str, context: ServerCallContext) -> None:
        # 任务记录是跨组织执行的审计凭据，不提供删除：撤销与取消都只是状态迁移。
        raise UnsupportedOperationError(message="A2A 任务不支持删除")


def _scope(context: ServerCallContext) -> tuple[str, str]:
    tenant_id = str(context.state.get("tenant_id") or "")
    identity_context = context.state.get("identity")
    organization_id = getattr(identity_context, "organization_id", "") if identity_context else ""
    if not tenant_id or not organization_id:
        raise TaskStateError("调用上下文缺少租户或组织身份")
    return tenant_id, str(organization_id)


def _to_task(payload: Any) -> Task:
    task = Task()
    if payload:
        ParseDict(payload, task, ignore_unknown_fields=True)
    return task


def _protocol_changed(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    """协议状态或产物数量变了才记一条事件，避免同状态反复落审计。"""
    before = (previous.get("status") or {}).get("state")
    after = (current.get("status") or {}).get("state")
    if before != after:
        return True
    return len(previous.get("artifacts") or []) != len(current.get("artifacts") or [])


def _to_ns(value: Any) -> int | None:
    if value is None:
        return None
    return int(value.timestamp() * 1_000_000_000)


def _from_ns(value: int | None):
    from datetime import UTC, datetime

    if value is None:
        return datetime.fromtimestamp(0, UTC)
    return datetime.fromtimestamp(value / 1_000_000_000, UTC)

"""IPX Team 协作的 Temporal 工作流（docs/project.md §7.3、§9.2）。

协作状态放在工作流里，而不是 HTTP 进程里：

* HTTP 只是入口——创建时启动工作流，之后只发信号、查状态；
* 工作流持有唯一的权威状态，任务推进、评审回环、超时升级都在这里决定；
* 每次状态变化通过 Activity 落到 PostgreSQL，作为读模型供列表页使用；
* 工作流重启后从历史事件重放出同样的状态，不依赖任何进程内存。

工作流体只调用确定性代码：``CollaborationRun`` 是纯聚合，没有时钟、没有
随机数、没有 I/O。时间统一取自 ``workflow.now()``，所以重放结果一致。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from services.team.activities import (
        mark_collaboration_workflow_failed,
        persist_collaboration_snapshot,
    )
    from services.team.orchestrator import (
        CollaborationRun,
        NoCapableAgent,
        ReviewLimitExceeded,
    )

TASK_QUEUE = "ipx-collaboration"
WORKFLOW_NAME = "CollaborationWorkflow"
MAX_REMEMBERED_RESULTS = 100


def workflow_id_for(run_id: str) -> str:
    return f"collaboration-{run_id}"


@dataclass
class CollaborationRequest:
    """启动参数：已分配好 Agent 的协作运行快照。"""

    run: dict[str, Any]
    task_timeout_seconds: int = 3600
    max_duration_seconds: int = 6 * 3600
    actor: str = ""


@dataclass(frozen=True)
class Command:
    """一条由信号带来的状态变更意图。"""

    kind: str
    command_id: str = ""
    task_id: str = ""
    result: Any = None
    error: str = ""
    verdict: str = ""
    reviewer: str = ""
    feedback: str = ""
    actor: str = ""


#: 命令到审计动作的映射，必须与数据库模式写入的动作名逐字一致。
_AUDIT_ACTIONS = {
    "start": "collaboration.task.start",
    "complete": "collaboration.task.complete",
    "fail": "collaboration.task.fail",
    "review": "collaboration.review",
}


def create_audit_event(run: Any, actor: str) -> dict[str, Any]:
    """创建协作的审计事件（纯函数，可脱离工作流单测）。"""
    return {
        "key": "create",
        "action": "collaboration.create",
        "actor": actor or "",
        "details": {"objective": run.objective, "tasks": len(run.tasks)},
    }


def command_audit_event(command: Command, version: int) -> dict[str, Any]:
    """把一条已应用的命令翻译成审计事件。

    ``key`` 取 ``command_id``：信号是单向的，重试与重放会带来同一条命令，
    稳定的 key 让落库保持幂等。工作流内部产生的命令（如超时失败）没有
    ``command_id``，退化为应用后的版本号，同样确定。
    """
    if command.kind == "review":
        details: dict[str, Any] = {"verdict": command.verdict}
    elif command.kind == "fail":
        details = {"task_id": command.task_id, "error": command.error}
    else:
        details = {"task_id": command.task_id}
    return {
        "key": command.command_id or f"version-{version}",
        "action": _AUDIT_ACTIONS.get(command.kind, f"collaboration.{command.kind}"),
        "actor": command.actor or "",
        "details": details,
    }


#: 领域异常到 HTTP 语义的映射，避免信号处理把「业务拒绝」伪装成成功。
_ERROR_KINDS: dict[type[BaseException], str] = {
    KeyError: "not_found",
    NoCapableAgent: "conflict",
    ReviewLimitExceeded: "conflict",
    ValueError: "invalid",
}
_ERROR_TYPES = tuple(_ERROR_KINDS)


class CollaborationSession:
    """工作流的确定性状态机。

    单独抽出来是为了能在普通单元测试里验证信号语义，而不必启动 Temporal。
    """

    def __init__(self, run: CollaborationRun) -> None:
        self.run = run
        self.version = 0
        self.pending: list[Command] = []
        self.command_results: dict[str, dict[str, Any]] = {}

    @property
    def terminal(self) -> bool:
        return self.run.terminal

    def enqueue(self, command: Command) -> None:
        self.pending.append(command)

    def apply_pending(self) -> list[Command]:
        applied: list[Command] = []
        while self.pending:
            command = self.pending.pop(0)
            if self.apply(command):
                applied.append(command)
        return applied

    def apply(self, command: Command) -> bool:
        try:
            payload = self._dispatch(command)
        except _ERROR_TYPES as error:
            kind = next(name for error_type, name in _ERROR_KINDS.items()
                        if isinstance(error, error_type))
            self._record(command, ok=False, kind=kind, message=str(error).strip("'\""))
            return False
        self.version += 1
        self._record(command, ok=True, kind="ok", message="", result=payload)
        return True

    def _dispatch(self, command: Command) -> dict[str, Any]:
        """执行命令并返回与数据库模式逐字一致的 ``result`` 载荷。"""
        if command.kind == "start":
            task = self.run.start(command.task_id)
            return {"task_id": task.spec.task_id, "status": task.status}
        if command.kind == "complete":
            task = self.run.complete(command.task_id, command.result)
            return {"task_id": task.spec.task_id, "status": task.status,
                    "run_status": self.run.status.value}
        if command.kind == "fail":
            task = self.run.fail(command.task_id, command.error or "task failed")
            return {"task_id": task.spec.task_id, "status": task.status,
                    "run_status": self.run.status.value}
        if command.kind == "review":
            status = self.run.review(verdict=command.verdict, reviewer=command.reviewer,
                                     feedback=command.feedback)
            return {"verdict": command.verdict, "status": status.value,
                    "revision": self.run.revision}
        raise ValueError(f"unsupported command: {command.kind}")

    def _record(self, command: Command, *, ok: bool, kind: str, message: str,
                result: dict[str, Any] | None = None) -> None:
        if not command.command_id:
            return
        self.command_results[command.command_id] = {
            "ok": ok, "kind": kind, "message": message, "result": result,
        }
        while len(self.command_results) > MAX_REMEMBERED_RESULTS:
            self.command_results.pop(next(iter(self.command_results)))

    def snapshot(self) -> dict[str, Any]:
        return {
            "run": self.run.to_dict(),
            "version": self.version,
            "terminal": self.terminal,
            "ready_tasks": [task.spec.task_id for task in self.run.ready_tasks()],
            "command_results": dict(self.command_results),
        }


@workflow.defn(name=WORKFLOW_NAME)
class CollaborationWorkflow:
    @workflow.init
    def __init__(self, request: CollaborationRequest) -> None:
        self._request = request
        self._session = CollaborationSession(CollaborationRun.from_dict(request.run))
        self._closed = False
        # 任务开始执行的工作流时间戳，用于判定超时；不用 wall clock。
        self._running_since: dict[str, float] = {}
        # 已产生但尚未落库的审计事件；随下一次快照一起提交，成功后清空。
        self._unsent_audit: list[dict[str, Any]] = []

    @workflow.run
    async def run(self, request: CollaborationRequest) -> dict[str, Any]:
        self._unsent_audit.append(create_audit_event(self._session.run, request.actor))
        try:
            await self._persist()
            deadline = workflow.now().timestamp() + request.max_duration_seconds

            while not self._session.terminal and not self._closed:
                timeout = max(0.0, deadline - workflow.now().timestamp())
                for started in self._running_since.values():
                    timeout = min(timeout, max(0.0, started + request.task_timeout_seconds
                                               - workflow.now().timestamp()))
                try:
                    await workflow.wait_condition(
                        lambda: bool(self._session.pending) or self._closed, timeout=timeout)
                except asyncio.TimeoutError:
                    pass

                if self._session.pending:
                    self._apply(self._session.apply_pending())
                    self._track_running()
                    await self._persist()
                    continue

                if workflow.now().timestamp() >= deadline:
                    self._session.run.cancel("collaboration deadline exceeded")
                    await self._persist()
                    break

                self._expire_stalled_tasks()
                await self._persist()

            return self._session.snapshot()
        except Exception as error:
            # Temporal retries workflow tasks from history. This best-effort
            # activity makes a terminal failure visible even if the workflow
            # cannot continue; it never alters the collaboration aggregate.
            await workflow.execute_activity(
                mark_collaboration_workflow_failed,
                args=[self._session.run.tenant_id, self._session.run.run_id,
                      workflow_id_for(self._session.run.run_id), str(error)],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=5),
            )
            raise

    # --- signals -----------------------------------------------------------
    @workflow.signal
    def start_task(self, task_id: str, command_id: str = "", actor: str = "") -> None:
        self._session.enqueue(Command("start", command_id=command_id, task_id=task_id,
                                      actor=actor))

    @workflow.signal
    def complete_task(self, task_id: str, result: Any = None, command_id: str = "",
                      actor: str = "") -> None:
        self._session.enqueue(Command("complete", command_id=command_id, task_id=task_id,
                                      result=result, actor=actor))

    @workflow.signal
    def fail_task(self, task_id: str, error: str = "", command_id: str = "",
                  actor: str = "") -> None:
        self._session.enqueue(Command("fail", command_id=command_id, task_id=task_id,
                                      error=error, actor=actor))

    @workflow.signal
    def review(self, verdict: str, reviewer: str = "", feedback: str = "",
               command_id: str = "", actor: str = "") -> None:
        self._session.enqueue(Command("review", command_id=command_id, verdict=verdict,
                                      reviewer=reviewer, feedback=feedback, actor=actor))

    @workflow.signal
    def cancel(self, reason: str = "") -> None:
        self._session.run.cancel(reason)
        self._closed = True

    # --- queries -----------------------------------------------------------
    @workflow.query
    def state(self) -> dict[str, Any]:
        return self._session.snapshot()

    # --- helpers -----------------------------------------------------------
    def _apply(self, commands: list[Command]) -> None:
        """把已生效的命令转成审计事件，等下一次 ``_persist`` 一起提交。"""
        for command in commands:
            self._unsent_audit.append(command_audit_event(command, self._session.version))

    def _track_running(self) -> None:
        now = workflow.now().timestamp()
        for task_id, task in self._session.run.tasks.items():
            if task.status == "RUNNING" and task_id not in self._running_since:
                self._running_since[task_id] = now
            elif task.status != "RUNNING":
                self._running_since.pop(task_id, None)

    def _expire_stalled_tasks(self) -> None:
        now = workflow.now().timestamp()
        for task_id, started in list(self._running_since.items()):
            if now - started >= self._request.task_timeout_seconds:
                command = Command(
                    "fail", task_id=task_id,
                    error=f"task exceeded {self._request.task_timeout_seconds}s without a result",
                )
                if self._session.apply(command):
                    self._apply([command])
                self._running_since.pop(task_id, None)

    async def _persist(self) -> None:
        status = self._session.run.status.value
        if status == "ACCEPTED":
            lifecycle_status = "COMPLETED"
        elif status == "FAILED":
            lifecycle_status = "FAILED"
        elif status == "CANCELLED":
            lifecycle_status = "CANCELLED"
        else:
            lifecycle_status = "RUNNING"
        await workflow.execute_activity(
            persist_collaboration_snapshot,
            args=[self._session.run.tenant_id, self._session.run.to_dict(),
                  self._session.version, self._unsent_audit,
                  workflow_id_for(self._session.run.run_id), lifecycle_status],
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=5),
        )
        self._unsent_audit = []

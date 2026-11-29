"""IPX Team 多 Agent 协作（文档 §7）。

Supervisor 只负责拆分目标，不负责执行；执行交给能力匹配到的子 Agent，
最后由 Reviewer 给出 ACCEPTED / REVISE。

三条约束来自文档，这里做成运行时检查：

1. 任务图必须是 DAG，且子任务只能在依赖完成后进入 ready；
2. Agent 之间传递资源 ID / 结构化摘要，不传整篇文档——``SharedContext``
   会拒绝超长引用，避免把大文件塞进消息；
3. REVISE 不能让流程无限打转，``max_revisions`` 用尽后必须升级给人。
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping

MAX_REFERENCE_CHARS = 512


class CollaborationStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    REVIEWING = "REVIEWING"
    ACCEPTED = "ACCEPTED"
    REVISING = "REVISING"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


#: 运行已经结束的状态集合。工作流与 HTTP 响应都从这里取，避免各判一套。
TERMINAL_STATUSES = frozenset({
    CollaborationStatus.ACCEPTED,
    CollaborationStatus.FAILED,
    CollaborationStatus.CANCELLED,
})


TASK_STATUSES = frozenset({"PENDING", "ASSIGNED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"})


class GraphError(ValueError):
    """任务图非法：重复 ID、未知依赖、成环。"""


class NoCapableAgent(RuntimeError):
    pass


class SharingError(ValueError):
    """协作消息里塞了正文而不是引用。"""


class ReviewLimitExceeded(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class AgentProfile:
    agent_id: str
    name: str
    capabilities: frozenset[str]
    max_parallel: int = 2

    def can_take(self, requires: Iterable[str]) -> bool:
        return set(requires) <= self.capabilities


@dataclass(frozen=True, slots=True)
class TaskSpec:
    task_id: str
    title: str
    requires: frozenset[str] = frozenset()
    depends_on: tuple[str, ...] = ()
    budget_tokens: int = 2000

    def __post_init__(self) -> None:
        if not self.task_id or not self.title:
            raise ValueError("task requires task_id and title")
        if self.budget_tokens < 1:
            raise ValueError("budget_tokens must be positive")

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "requires": sorted(self.requires),
            "depends_on": list(self.depends_on),
            "budget_tokens": self.budget_tokens,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TaskSpec:
        return cls(
            task_id=data["task_id"],
            title=data["title"],
            requires=frozenset(data.get("requires") or ()),
            depends_on=tuple(data.get("depends_on") or ()),
            budget_tokens=int(data.get("budget_tokens", 2000)),
        )


@dataclass
class SubTask:
    spec: TaskSpec
    status: str = "PENDING"
    assignee: str | None = None
    attempts: int = 0
    result: Any = None
    error: str | None = None

    def transition(self, target: str) -> None:
        if target not in TASK_STATUSES:
            raise ValueError(f"unknown task status: {target}")
        self.status = target

    def to_dict(self) -> dict[str, Any]:
        return {
            "spec": self.spec.to_dict(),
            "status": self.status,
            "assignee": self.assignee,
            "attempts": self.attempts,
            "result": self.result,
            "error": self.error,
        }


class TaskGraph:
    """任务 DAG：编译期校验，运行期给出就绪集合。"""

    def __init__(self, specs: Iterable[TaskSpec]) -> None:
        self.tasks: dict[str, TaskSpec] = {}
        for spec in specs:
            if spec.task_id in self.tasks:
                raise GraphError(f"duplicate task id: {spec.task_id}")
            self.tasks[spec.task_id] = spec
        if not self.tasks:
            raise GraphError("task graph must not be empty")
        for spec in self.tasks.values():
            missing = set(spec.depends_on) - self.tasks.keys()
            if missing:
                raise GraphError(f"task {spec.task_id} depends on unknown tasks: {sorted(missing)}")
            if spec.task_id in spec.depends_on:
                raise GraphError(f"task {spec.task_id} cannot depend on itself")
        self.levels = self._levels()

    def _levels(self) -> tuple[tuple[str, ...], ...]:
        incoming = {task_id: set(spec.depends_on) for task_id, spec in self.tasks.items()}
        children: dict[str, list[str]] = defaultdict(list)
        for child, parents in incoming.items():
            for parent in parents:
                children[parent].append(child)
        indegree = {task_id: len(parents) for task_id, parents in incoming.items()}
        ready = sorted(task_id for task_id, degree in indegree.items() if degree == 0)
        levels: list[tuple[str, ...]] = []
        visited = 0
        while ready:
            level = tuple(ready)
            levels.append(level)
            visited += len(level)
            ready = []
            for task_id in level:
                for child in children[task_id]:
                    indegree[child] -= 1
                    if indegree[child] == 0:
                        ready.append(child)
            ready.sort()
        if visited != len(self.tasks):
            raise GraphError("task dependency graph contains a cycle")
        return tuple(levels)

    def ready(self, completed: Iterable[str]) -> list[TaskSpec]:
        done = set(completed)
        return [spec for spec in self.tasks.values()
                if spec.task_id not in done and set(spec.depends_on) <= done]

    def order(self) -> tuple[str, ...]:
        return tuple(task_id for level in self.levels for task_id in level)

    def to_dict(self) -> dict[str, Any]:
        return {"tasks": [self.tasks[task_id].to_dict() for task_id in self.order()]}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TaskGraph:
        return cls(TaskSpec.from_dict(item) for item in data["tasks"])


class SharedContext:
    """Agent 之间的共享任务上下文：只存引用与结构化摘要。"""

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def put(self, key: str, reference: str) -> None:
        if not isinstance(reference, str) or not reference.strip():
            raise SharingError("shared context values must be non-empty strings")
        if len(reference) > MAX_REFERENCE_CHARS or "\n\n" in reference:
            raise SharingError(
                "share a resource id or structured summary, not the document body"
            )
        self._values[key] = reference

    def get(self, key: str) -> str:
        return self._values[key]

    def snapshot(self) -> dict[str, str]:
        return dict(self._values)


@dataclass
class CollaborationRun:
    objective: str
    graph: TaskGraph
    tenant_id: str = ""
    #: 数据库列是 UUID，这里就用带连字符的规范形式，避免「创建响应」
    #: 和「列表响应」返回两种不同写法。
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    status: CollaborationStatus = CollaborationStatus.PENDING
    revision: int = 0
    max_revisions: int = 3
    tasks: dict[str, SubTask] = field(default_factory=dict)
    messages: list[dict[str, Any]] = field(default_factory=list)
    shared: SharedContext = field(default_factory=SharedContext)

    def __post_init__(self) -> None:
        if self.max_revisions < 0:
            raise ValueError("max_revisions cannot be negative")
        self.tasks = {spec.task_id: SubTask(spec=spec) for spec in self.graph.tasks.values()}

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    def assign(self, profiles: Iterable[AgentProfile]) -> dict[str, str]:
        """能力匹配 + 负载均衡；没有可用 Agent 时明确报错，而不是静默跳过。"""
        pool = list(profiles)
        load: dict[str, int] = defaultdict(int)
        assignments: dict[str, str] = {}
        for task_id in self.graph.order():
            task = self.tasks[task_id]
            candidates = [profile for profile in pool if profile.can_take(task.spec.requires)]
            if not candidates:
                raise NoCapableAgent(
                    f"task {task_id} requires {sorted(task.spec.requires)} but no agent advertises them"
                )
            candidates.sort(key=lambda profile: (load[profile.agent_id], profile.agent_id))
            chosen = next((profile for profile in candidates
                           if load[profile.agent_id] < profile.max_parallel), None)
            if chosen is None:
                raise NoCapableAgent(f"all capable agents are at max_parallel for task {task_id}")
            load[chosen.agent_id] += 1
            task.assignee = chosen.agent_id
            task.transition("ASSIGNED")
            assignments[task_id] = chosen.agent_id
        self.status = CollaborationStatus.RUNNING
        return assignments

    def ready_tasks(self) -> list[SubTask]:
        completed = {task_id for task_id, task in self.tasks.items() if task.status == "SUCCEEDED"}
        return [self.tasks[spec.task_id] for spec in self.graph.ready(completed)
                if self.tasks[spec.task_id].status in {"PENDING", "ASSIGNED"}]

    def start(self, task_id: str) -> SubTask:
        task = self._task(task_id)
        if task.status not in {"ASSIGNED", "PENDING"}:
            raise ValueError(f"task {task_id} cannot start from {task.status}")
        if task.status == "PENDING":
            raise ValueError(f"task {task_id} has no assignee; call assign() first")
        unmet = [dependency for dependency in task.spec.depends_on
                 if self.tasks[dependency].status != "SUCCEEDED"]
        if unmet:
            raise ValueError(f"task {task_id} is blocked by unfinished dependencies: {sorted(unmet)}")
        task.transition("RUNNING")
        return task

    def complete(self, task_id: str, result: Any) -> SubTask:
        task = self._task(task_id)
        if task.status != "RUNNING":
            raise ValueError(f"task {task_id} is not running")
        task.result = result
        task.transition("SUCCEEDED")
        self.messages.append({"type": "task_result", "task_id": task_id, "agent_id": task.assignee})
        if all(item.status == "SUCCEEDED" for item in self.tasks.values()):
            self.status = CollaborationStatus.REVIEWING
        return task

    def fail(self, task_id: str, error: str) -> SubTask:
        task = self._task(task_id)
        task.error = error
        task.transition("FAILED")
        self.status = CollaborationStatus.FAILED
        return task

    def cancel(self, reason: str = "") -> CollaborationStatus:
        """终止运行。已经结束的运行保持原状——取消不能把 ACCEPTED 改写成 CANCELLED。"""
        if self.status in {CollaborationStatus.ACCEPTED, CollaborationStatus.FAILED,
                           CollaborationStatus.CANCELLED}:
            return self.status
        self.messages.append({"type": "cancelled", "reason": reason})
        self.status = CollaborationStatus.CANCELLED
        return self.status

    def review(self, *, verdict: str, reviewer: str, feedback: str = "") -> CollaborationStatus:
        """Reviewer 裁决；REVISE 会重置未通过的任务并受 revision 上限约束。"""
        if verdict not in {"ACCEPT", "REVISE"}:
            raise ValueError("verdict must be ACCEPT or REVISE")
        if self.status not in {CollaborationStatus.REVIEWING, CollaborationStatus.REVISING}:
            raise ValueError(f"run cannot be reviewed from {self.status.value}")
        self.messages.append({"type": "review", "verdict": verdict, "reviewer": reviewer,
                              "feedback": feedback, "revision": self.revision})
        if verdict == "ACCEPT":
            self.status = CollaborationStatus.ACCEPTED
            return self.status

        if self.revision >= self.max_revisions:
            raise ReviewLimitExceeded(
                f"run {self.run_id} reached max_revisions={self.max_revisions}; escalate to a human"
            )
        self.revision += 1
        for task in self.tasks.values():
            if task.status in {"SUCCEEDED", "RUNNING", "ASSIGNED"}:
                task.status = "PENDING"
                task.result = None
                task.attempts += 1
        self.status = CollaborationStatus.REVISING
        return self.status

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "tenant_id": self.tenant_id,
            "objective": self.objective,
            "status": self.status.value,
            "revision": self.revision,
            "max_revisions": self.max_revisions,
            "tasks": {task_id: task.to_dict() for task_id, task in self.tasks.items()},
            "messages": list(self.messages),
            "shared": self.shared.snapshot(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CollaborationRun:
        """从持久化快照恢复；任务图会重新校验，损坏的图直接拒绝。"""
        tasks = data["tasks"]
        graph = TaskGraph(TaskSpec.from_dict(item["spec"]) for item in tasks.values())
        run = cls(
            objective=data["objective"],
            graph=graph,
            tenant_id=str(data.get("tenant_id") or ""),
            run_id=data["run_id"],
            status=CollaborationStatus(data["status"]),
            revision=int(data.get("revision", 0)),
            max_revisions=int(data.get("max_revisions", 3)),
        )
        for task_id, item in tasks.items():
            task = run.tasks[task_id]
            task.status = item["status"]
            task.assignee = item.get("assignee")
            task.attempts = int(item.get("attempts", 0))
            task.result = item.get("result")
            task.error = item.get("error")
        run.messages = list(data.get("messages") or [])
        for key, value in (data.get("shared") or {}).items():
            run.shared.put(key, value)
        return run

    def _task(self, task_id: str) -> SubTask:
        task = self.tasks.get(task_id)
        if task is None:
            raise KeyError(f"unknown task: {task_id}")
        return task

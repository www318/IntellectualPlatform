"""协作 API 的请求体与构造逻辑。

两种执行引擎（数据库模式 / Temporal 模式）共用同一套契约与同一条装配路径，
避免两边对「任务图合法性」「能力匹配」的解释出现分歧。
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from services.team import AgentProfile, CollaborationRun, TaskGraph, TaskSpec


class TaskBody(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=300)
    requires: list[str] = Field(default_factory=list, max_length=20)
    depends_on: list[str] = Field(default_factory=list, max_length=50)
    budget_tokens: int = Field(default=2000, ge=1, le=200_000)


class AgentBody(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(default="", max_length=120)
    capabilities: list[str] = Field(default_factory=list, max_length=20)
    max_parallel: int = Field(default=2, ge=1, le=8)


class CollaborationCreate(BaseModel):
    objective: str = Field(min_length=1, max_length=2000)
    tasks: list[TaskBody] = Field(min_length=1, max_length=50)
    agents: list[AgentBody] = Field(min_length=1, max_length=20)
    max_revisions: int = Field(default=3, ge=0, le=10)


class TaskResultBody(BaseModel):
    result: Any = None


class TaskFailureBody(BaseModel):
    error: str = Field(min_length=1, max_length=1000)


class ReviewBody(BaseModel):
    verdict: Literal["ACCEPT", "REVISE"]
    feedback: str = Field(default="", max_length=2000)


class ReconcileBody(BaseModel):
    """UNCERTAIN 执行的人工对账动作；版本用于拒绝过期页面提交。"""

    action: Literal["recheck", "accept", "mark_failed", "defer"]
    note: str = Field(default="", max_length=2000)
    expected_version: int = Field(default=0, ge=0)


def compile_graph(body: CollaborationCreate) -> TaskGraph:
    """构造并校验任务图；非法图抛 ``GraphError``，由路由翻译成 422。"""
    return TaskGraph(
        TaskSpec(
            task_id=task.id,
            title=task.title,
            requires=frozenset(task.requires),
            depends_on=tuple(task.depends_on),
            budget_tokens=task.budget_tokens,
        )
        for task in body.tasks
    )


def new_run(body: CollaborationCreate, graph: TaskGraph, tenant_id: str) -> CollaborationRun:
    return CollaborationRun(
        objective=body.objective,
        graph=graph,
        tenant_id=tenant_id,
        max_revisions=body.max_revisions,
    )


def assign_agents(run: CollaborationRun, body: CollaborationCreate) -> dict[str, str]:
    """能力匹配 + 负载均衡；没有可用 Agent 时抛 ``NoCapableAgent``。"""
    return run.assign(
        AgentProfile(
            agent_id=agent.id,
            name=agent.name or agent.id,
            capabilities=frozenset(agent.capabilities),
            max_parallel=agent.max_parallel,
        )
        for agent in body.agents
    )


def view(run: CollaborationRun, version: int, **extra: Any) -> dict:
    payload = run.to_dict()
    payload["version"] = version
    payload["ready_tasks"] = [task.spec.task_id for task in run.ready_tasks()]
    payload["terminal"] = run.terminal
    payload.update(extra)
    return payload

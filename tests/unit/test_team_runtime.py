"""多 Agent 团队的分解与任务图校验（纯内存，不需要数据库）。"""
from __future__ import annotations

import pytest

from services.agent_runtime import team as team_runtime

MEMBERS = [
    {"id": "a1", "name": "架构师", "description": "系统设计"},
    {"id": "a2", "name": "测试工程师", "description": "质量把关"},
]


def test_normalise_resolves_member_names_and_keeps_dependencies():
    tasks = team_runtime.normalise_tasks(
        [
            {"task_key": "design", "title": "设计", "instruction": "产出架构方案", "agent": "架构师"},
            {"task_key": "verify", "title": "评审", "instruction": "评审方案", "agent": "测试工程师",
             "depends_on": ["design"]},
        ],
        MEMBERS, 6,
    )
    assert [task["agent_id"] for task in tasks] == ["a1", "a2"]
    assert tasks[1]["depends_on"] == ("design",)
    assert [len(level) for level in team_runtime.task_levels(tasks)] == [1, 1]


def test_parallel_tasks_share_one_level_and_unknown_agent_falls_back():
    tasks = team_runtime.normalise_tasks(
        [
            {"task_key": "left", "instruction": "左", "agent": "不存在的人"},
            {"task_key": "right", "instruction": "右", "agent": "a2"},
        ],
        MEMBERS, 6,
    )
    assert tasks[0]["agent_id"] == MEMBERS[0]["id"]
    assert [len(level) for level in team_runtime.task_levels(tasks)] == [2]


@pytest.mark.parametrize("payload", [
    [{"task_key": "t1", "instruction": "一"}, {"task_key": "t1", "instruction": "二"}],
    [{"task_key": "t1", "instruction": "一", "depends_on": ["missing"]}],
    [{"task_key": "t1", "instruction": "一", "depends_on": ["t2"]},
     {"task_key": "t2", "instruction": "二", "depends_on": ["t1"]}],
    [{"task_key": "t1", "instruction": "一", "depends_on": ["t1"]}],
    [{"task_key": "t1", "instruction": ""}],
    [],
])
def test_invalid_plans_are_rejected(payload):
    with pytest.raises(team_runtime.TeamPlanError):
        team_runtime.normalise_tasks(payload, MEMBERS, 6)


def test_plan_is_truncated_to_budget_and_falls_back_without_a_model(monkeypatch):
    monkeypatch.setenv("IPX_PLANNER_MODE", "off")
    fallback = team_runtime.plan_tasks("分析这批合同的付款风险", MEMBERS, 4)
    assert len(fallback) == 1
    assert fallback[0]["instruction"] == "分析这批合同的付款风险"
    assert fallback[0]["agent_id"] == MEMBERS[0]["id"]

    tasks = team_runtime.normalise_tasks(
        [{"task_key": f"t{index}", "instruction": "任务"} for index in range(8)],
        MEMBERS, 3,
    )
    assert [task["task_key"] for task in tasks] == ["t0", "t1", "t2"]


def test_team_worktree_count_must_match_planned_children(monkeypatch):
    import asyncio

    monkeypatch.setenv("IPX_PLANNER_MODE", "off")

    class NoWrites:
        def execute(self, *_args, **_kwargs):
            raise AssertionError("invalid Worktree assignment must fail before persistence")

    with pytest.raises(team_runtime.TeamPlanError, match="独立 Worktree"):
        asyncio.run(team_runtime.execute_team_run(
            NoWrites(), tenant_id="tenant", user_id="user",
            team={"id": "team", "max_tasks": 2, "max_parallel": 1},
            knowledge_base_id="kb", objective="split work", members=MEMBERS,
            worktrees=[{"id": "worktree-1"}, {"id": "worktree-2"}],
        ))


def test_waiting_child_is_polled_until_approval_resume_completes(monkeypatch):
    """An approval-gated Coder/QA child must not fail the team while it is paused."""
    import asyncio

    monkeypatch.setattr(team_runtime, "TEAM_APPROVAL_POLL_SECONDS", 0)
    states = iter([
        {"status": "running", "answer": "", "error": ""},
        {"status": "waiting_approval", "answer": "", "error": ""},
        {"status": "completed", "answer": "done", "error": ""},
    ])

    class Probe:
        def execute(self, *_args, **_kwargs):
            return self

        def fetchone(self):
            return next(states)

        def close(self):
            pass

    class Database:
        def connect(self, _tenant):
            return Probe()

    result = asyncio.run(team_runtime._wait_for_approval_resume(
        {"run_id": "child", "status": "waiting_approval"},
        tenant_id="tenant", database=Database(), deadline=10**12,
    ))

    assert result["run_id"] == "child"
    assert result["status"] == "completed"
    assert result["answer"] == "done"

from __future__ import annotations

import pytest

from services.team import (
    AgentProfile,
    CollaborationRun,
    CollaborationStatus,
    GraphError,
    NoCapableAgent,
    ReviewLimitExceeded,
    SharedContext,
    SharingError,
    TaskGraph,
    TaskSpec,
)


def graph() -> TaskGraph:
    return TaskGraph([
        TaskSpec("collect", "收集供应商资料", requires=frozenset({"research"})),
        TaskSpec("analyze", "财务与风险分析", requires=frozenset({"finance"}),
                 depends_on=("collect",)),
        TaskSpec("report", "生成报告", requires=frozenset({"writing"}), depends_on=("analyze",)),
    ])


def profiles() -> list[AgentProfile]:
    return [
        AgentProfile("agent-research", "研究 Agent", frozenset({"research"})),
        AgentProfile("agent-finance", "财务 Agent", frozenset({"finance"})),
        AgentProfile("agent-writer", "写作 Agent", frozenset({"writing"})),
    ]


def test_graph_validates_cycles_unknown_dependencies_and_duplicates():
    with pytest.raises(GraphError, match="duplicate"):
        TaskGraph([TaskSpec("a", "A"), TaskSpec("a", "B")])
    with pytest.raises(GraphError, match="unknown"):
        TaskGraph([TaskSpec("a", "A", depends_on=("ghost",))])
    with pytest.raises(GraphError, match="cycle"):
        TaskGraph([TaskSpec("a", "A", depends_on=("b",)), TaskSpec("b", "B", depends_on=("a",))])
    assert graph().levels == (("collect",), ("analyze",), ("report",))


def test_assignment_requires_capabilities_and_respects_parallel_limits():
    run = CollaborationRun(objective="评估新供应商", graph=graph(), tenant_id="tenant-1")
    assignments = run.assign(profiles())
    assert assignments == {"collect": "agent-research", "analyze": "agent-finance",
                           "report": "agent-writer"}
    assert run.status is CollaborationStatus.RUNNING

    with pytest.raises(NoCapableAgent, match="writing"):
        CollaborationRun(objective="x", graph=graph()).assign(profiles()[:2])

    tight = TaskGraph([TaskSpec("a", "A", requires=frozenset({"research"})),
                       TaskSpec("b", "B", requires=frozenset({"research"}))])
    busy = [AgentProfile("only", "唯一", frozenset({"research"}), max_parallel=1)]
    with pytest.raises(NoCapableAgent, match="max_parallel"):
        CollaborationRun(objective="x", graph=tight).assign(busy)


def test_tasks_wait_for_dependencies_and_run_moves_to_review():
    run = CollaborationRun(objective="评估新供应商", graph=graph(), tenant_id="tenant-1")
    run.assign(profiles())

    assert [task.spec.task_id for task in run.ready_tasks()] == ["collect"]
    run.start("collect")
    run.complete("collect", {"documents": 12})

    assert [task.spec.task_id for task in run.ready_tasks()] == ["analyze"]
    with pytest.raises(ValueError, match="not running"):
        run.complete("analyze", {})

    for task_id in ("analyze", "report"):
        run.start(task_id)
        run.complete(task_id, {"ok": True})
    assert run.status is CollaborationStatus.REVIEWING


def test_revise_resets_tasks_and_enforces_revision_limit():
    run = CollaborationRun(objective="评估新供应商", graph=graph(), tenant_id="tenant-1",
                           max_revisions=1)
    run.assign(profiles())
    for task_id in ("collect", "analyze", "report"):
        run.start(task_id)
        run.complete(task_id, {"ok": True})

    assert run.review(verdict="REVISE", reviewer="legal-lead", feedback="缺少违约条款") is (
        CollaborationStatus.REVISING)
    assert run.revision == 1
    assert {task.status for task in run.tasks.values()} == {"PENDING"}
    assert all(task.attempts == 1 for task in run.tasks.values())

    with pytest.raises(ReviewLimitExceeded, match="escalate"):
        run.review(verdict="REVISE", reviewer="legal-lead")

    with pytest.raises(ValueError, match="verdict"):
        run.review(verdict="MAYBE", reviewer="legal-lead")


def test_shared_context_only_accepts_references():
    shared = SharedContext()
    shared.put("supplier", "entity:supplier-42")
    shared.put("summary", "收入增长 12%；毛利率 31%")
    assert shared.get("supplier") == "entity:supplier-42"

    with pytest.raises(SharingError, match="document body"):
        shared.put("contract", "正文\n\n" + "很长的合同正文" * 200)
    with pytest.raises(SharingError, match="non-empty"):
        shared.put("empty", "  ")

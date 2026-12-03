"""延迟加载工具 schema：目录先给名字，选中后再补全参数。

对应 docs/desktop-agent-cc-haha-adoption-guide.md 第四节「延迟加载工具」：
工具池变大时第一轮只下发名称与简述，命中后再注入完整 schema；授权、风险和
参数校验仍然在服务端按完整 schema 做。
"""
from __future__ import annotations

from services.agent_runtime.planner import build_plan
from services.agent_runtime.tool_selector import (
    CATALOG_MAX_TOOLS,
    defer_limit,
    render_tool_catalog,
    split_tool_pool,
)


def _tool(name: str, description: str = "", **properties) -> dict:
    schema = {"type": "object", "properties": properties or {}}
    return {"name": name, "description": description, "input_schema": schema, "risk_level": "LOW"}


def _arguments(step) -> dict:
    """去掉平台注入的 ``__schema__``，只看模型给出的参数。"""
    return {key: value for key, value in step.arguments.items() if not key.startswith("__")}


def _pool(size: int) -> list[dict]:
    tools = [
        _tool("knowledge_search", "检索知识库", query={"type": "string"}),
        _tool("local_read_file", "读取工作区文件", path={"type": "string"}),
    ]
    for index in range(size):
        tools.append(_tool(f"mcp_tool_{index}", f"外部工具 {index}", q={"type": "string"}))
    return tools


def test_a_small_pool_is_not_split(monkeypatch):
    monkeypatch.setenv("IPX_TOOL_DEFER_LIMIT", "10")
    core, deferred, trace = split_tool_pool(_pool(3), "检索部署记录")

    # 池子不大就别引入一次额外的规划往返。
    assert deferred == []
    assert len(core) == 5
    assert trace["reason"] == "pool_below_limit"


def test_zero_disables_deferral(monkeypatch):
    monkeypatch.setenv("IPX_TOOL_DEFER_LIMIT", "0")
    core, deferred, trace = split_tool_pool(_pool(50), "检索部署记录")

    assert deferred == []
    assert trace["enabled"] is False
    assert trace["reason"] == "disabled"


def test_the_core_pool_keeps_the_essential_tools(monkeypatch):
    monkeypatch.setenv("IPX_TOOL_DEFER_LIMIT", "3")
    core, deferred, trace = split_tool_pool(_pool(30), "检索部署记录")

    names = [tool["name"] for tool in core]
    assert "knowledge_search" in names
    assert len(core) == 3
    assert len(deferred) == 29
    assert trace["deferred"] == 29
    assert trace["catalog"] == min(29, CATALOG_MAX_TOOLS)


def test_the_catalog_lists_names_and_says_how_to_expand(monkeypatch):
    catalog = render_tool_catalog(_pool(5)[2:])
    assert "mcp_tool_0" in catalog
    assert "完整参数" in catalog


def test_defer_limit_is_clamped(monkeypatch):
    monkeypatch.setenv("IPX_TOOL_DEFER_LIMIT", "-5")
    assert defer_limit() == 0
    monkeypatch.setenv("IPX_TOOL_DEFER_LIMIT", "999")
    assert defer_limit() == 200
    monkeypatch.setenv("IPX_TOOL_DEFER_LIMIT", "nonsense")
    assert defer_limit() == 20


def test_the_second_pass_receives_only_the_selected_schema(monkeypatch):
    monkeypatch.setenv("IPX_TOOL_DEFER_LIMIT", "2")
    seen: list[list[str]] = []

    def planner(question, schema):
        names = [entry["function"]["name"] for entry in schema]
        seen.append(names)
        if len(seen) == 1:
            # 第一轮只有目录：模型能写出工具名，但拿不到参数定义。
            assert "mcp_tool_7" in question
            return [{"step_id": "step1", "tool": "mcp_tool_7", "arguments": {}}]
        return [{"step_id": "step1", "tool": "mcp_tool_7", "arguments": {"q": "部署记录"}}]

    plan = build_plan("用外部工具查部署记录", _pool(20), planner=planner)

    assert seen[0] == ["knowledge_search", "local_read_file"]
    # 第二轮只补发被选中的那个工具，而不是把整个池子再发一遍。
    assert seen[1] == ["mcp_tool_7"]
    assert _arguments(plan.steps[0]) == {"q": "部署记录"}
    assert plan.tool_search["expanded"] == ["mcp_tool_7"]
    assert plan.tool_search["deferred"] == 20


def test_the_second_pass_cannot_widen_the_plan(monkeypatch):
    monkeypatch.setenv("IPX_TOOL_DEFER_LIMIT", "2")
    calls: list[int] = []

    def planner(question, schema):
        calls.append(1)
        if len(calls) == 1:
            return [{"step_id": "step1", "tool": "mcp_tool_1", "arguments": {}}]
        # 第二轮擅自加了一个没被选中的工具：必须被丢弃。
        return [
            {"step_id": "step1", "tool": "mcp_tool_1", "arguments": {"q": "部署记录"}},
            {"step_id": "step2", "tool": "mcp_tool_9", "arguments": {"q": "越权"}},
        ]

    plan = build_plan("用外部工具查部署记录", _pool(20), planner=planner)

    assert [step.tool for step in plan.steps] == ["mcp_tool_1"]
    assert _arguments(plan.steps[0]) == {"q": "部署记录"}


def test_a_failed_second_pass_keeps_the_first_plan(monkeypatch):
    monkeypatch.setenv("IPX_TOOL_DEFER_LIMIT", "2")
    calls: list[int] = []

    def planner(question, schema):
        calls.append(1)
        if len(calls) == 1:
            return [{"step_id": "step1", "tool": "mcp_tool_2", "arguments": {"q": "部署记录"}}]
        raise RuntimeError("model unavailable")

    plan = build_plan("用外部工具查部署记录", _pool(20), planner=planner)

    # 第二轮失败不丢第一轮的计划；参数仍会经过服务端 schema 校验。
    assert plan.steps[0].tool == "mcp_tool_2"
    assert plan.tool_search["expansion"] == "planner_failed"

"""规划参数的诚实性：空的必需参数不能真的发给工具。

来自一次真实运行：模型规划了 local_list_dir → local_search_files → local_read_file，
第三步只给了 ``arguments={"path": ""}``，也没有声明依赖，执行时报
``argument 'path' is required``，整轮因此停下来。这里固定住三条约束：

* 空的必需参数不算参数值；
* 只丢掉跑不了的那一步，同计划里能执行的步骤保留；
* 依赖被丢掉时，依赖它的步骤一起丢掉，不留半截计划。
"""
from __future__ import annotations

from services.agent_runtime.orchestrator import Plan, PlanStep, resolve_arguments
from services.agent_runtime.planner import _build_steps, build_plan

PATH_SCHEMA = {
    "type": "object",
    "properties": {"path": {"type": "string"}},
    "required": ["path"],
    "additionalProperties": False,
}

LOCAL_TOOLS = [
    {
        "name": "local_list_dir",
        "enabled": True,
        "description": "列出工作区目录",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "local_search_files",
        "enabled": True,
        "description": "按文件名搜索工作区文件",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "local_read_file",
        "enabled": True,
        "description": "读取工作区文件",
        "input_schema": PATH_SCHEMA,
    },
]


def _planner(steps):
    return lambda question, schemas: steps


def test_blank_required_argument_drops_only_that_step():
    plan = build_plan(
        "desktop分析项目",
        LOCAL_TOOLS,
        _planner(
            [
                {"step_id": "step1", "tool": "local_list_dir", "arguments": {"path": "."}},
                {"step_id": "step2", "tool": "local_search_files", "arguments": {"query": "desktop"}},
                {"step_id": "step3", "tool": "local_read_file", "arguments": {"path": ""}},
            ]
        ),
    )

    assert [step.tool for step in plan.steps] == ["local_list_dir", "local_search_files"]


def test_missing_required_argument_without_dependency_is_not_sent():
    plan = build_plan(
        "读一下说明文件",
        LOCAL_TOOLS,
        _planner([{"step_id": "step1", "tool": "local_read_file", "arguments": {}}]),
    )

    # 模型这一步不可执行：整份计划作废，回落到确定性计划。兜底里的读文件步骤
    # 可以没有 path，但必须声明依赖，由依赖交接从前一步结果里取真实路径。
    for step in plan.steps:
        if step.tool == "local_read_file" and not str(step.arguments.get("path", "")).strip():
            assert step.depends_on, "缺少 path 的读文件步骤必须声明依赖"


def test_steps_depending_on_a_dropped_step_are_dropped_too():
    plan = build_plan(
        "desktop分析项目",
        LOCAL_TOOLS,
        _planner(
            [
                {"step_id": "step1", "tool": "local_search_files", "arguments": {"query": "desktop"}},
                {"step_id": "step2", "tool": "local_read_file", "arguments": {"path": ""},
                 "depends_on": ["step3"]},
                {"step_id": "step3", "tool": "local_read_file", "arguments": {}},
            ]
        ),
    )

    # step3 不可执行 → step2 也失去依赖，只剩搜索步骤。
    assert [step.tool for step in plan.steps] == ["local_search_files"]


def test_blank_path_is_filled_from_the_search_result():
    step = PlanStep(
        step_id="step2",
        tool="local_read_file",
        arguments={"path": "", "__schema__": PATH_SCHEMA},
        depends_on=["step1"],
    )
    resolved = resolve_arguments(
        step,
        {
            "step1": {
                "count": 2,
                "results": [
                    {"path": "desktop/package.json", "name": "package.json"},
                    {"path": "desktop/README.md", "name": "README.md"},
                ],
            }
        },
    )

    assert resolved["path"] == "desktop/package.json"


def test_reference_with_list_index_is_resolved():
    step = PlanStep(
        step_id="step2",
        tool="local_read_file",
        arguments={"path": "{{step1.results.0.path}}", "__schema__": PATH_SCHEMA},
        depends_on=["step1"],
    )
    resolved = resolve_arguments(
        step,
        {"step1": {"results": [{"path": "desktop/src-tauri/tauri.conf.json"}]}},
    )

    assert resolved["path"] == "desktop/src-tauri/tauri.conf.json"


def test_embedded_placeholders_in_json_content_are_resolved():
    step = PlanStep(
        step_id="step5",
        tool="publish_artifact",
        arguments={
            "name": "qa-verdict",
            "content": '{"checks":[{"evidence":{"artifact_ids":["{{step4.artifacts.0.id}}"]}}]}',
        },
        depends_on=["step4"],
    )
    resolved = resolve_arguments(
        step,
        {"step4": {"artifacts": [{"id": "artifact-report-id"}]}},
    )

    assert resolved["content"] == '{"checks":[{"evidence":{"artifact_ids":["artifact-report-id"]}}]}'


def test_unresolved_embedded_placeholder_is_not_silently_removed():
    step = PlanStep(
        step_id="step5",
        tool="publish_artifact",
        arguments={"name": "qa-verdict", "content": "evidence={{step9.artifacts.0.id}}"},
    )

    resolved = resolve_arguments(step, {})

    assert resolved["content"] == "evidence={{step9.artifacts.0.id}}"


def test_optional_blank_argument_is_kept_as_is():
    search = PlanStep(
        step_id="step1",
        tool="local_search_files",
        arguments={"path": "", "query": "desktop", "__schema__": LOCAL_TOOLS[1]["input_schema"]},
    )
    # path 不是必需参数：空串是工具自己的"根目录"语义，不能被悄悄清掉。
    resolved = resolve_arguments(search, {})
    assert resolved == {"path": "", "query": "desktop"}


WRITE_TOOLS = [
    {
        "name": "local_write_file",
        "enabled": True,
        "description": "写入工作区文件",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "local_apply_patch",
        "enabled": True,
        "description": "修改工作区文件",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "edits": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"old": {"type": "string"}, "new": {"type": "string"}},
                        "required": ["old", "new"],
                    },
                },
            },
            "required": ["path", "edits"],
            "additionalProperties": False,
        },
    },
]


def test_write_without_content_is_dropped_even_when_it_depends_on_a_read():
    plan = build_plan(
        "读取桌面项目文件并修改说明",
        WRITE_TOOLS + LOCAL_TOOLS,
        _planner([
            {"step_id": "step1", "tool": "local_read_file", "arguments": {"path": "public/index.html"}},
            {"step_id": "step2", "tool": "local_write_file", "arguments": {"path": "public/index.html"},
             "depends_on": ["step1"]},
        ]),
    )

    assert [step.tool for step in plan.steps] == ["local_read_file"]


def test_patch_without_edits_is_dropped_even_when_it_depends_on_a_read():
    plan = build_plan(
        "读取桌面项目文件并修改说明",
        WRITE_TOOLS + LOCAL_TOOLS,
        _planner([
            {"step_id": "step1", "tool": "local_read_file", "arguments": {"path": "public/index.html"}},
            {"step_id": "step2", "tool": "local_apply_patch", "arguments": {"path": "public/index.html"},
             "depends_on": ["step1"]},
        ]),
    )

    assert [step.tool for step in plan.steps] == ["local_read_file"]


def test_explicit_write_content_and_edits_are_kept():
    plan = build_plan(
        "读取桌面项目文件并修改说明",
        WRITE_TOOLS + LOCAL_TOOLS,
        _planner([
            {"step_id": "step1", "tool": "local_read_file", "arguments": {"path": "public/index.html"}},
            {"step_id": "step2", "tool": "local_write_file",
             "arguments": {"path": "public/index.html", "content": "<h1>新</h1>"},
             "depends_on": ["step1"]},
            {"step_id": "step3", "tool": "local_apply_patch",
             "arguments": {"path": "public/index.html", "edits": [{"old": "a", "new": "b"}]},
             "depends_on": ["step2"]},
        ]),
    )

    assert [step.tool for step in plan.steps] == ["local_read_file", "local_write_file", "local_apply_patch"]


def test_non_strict_fallback_still_drops_write_steps_without_the_change():
    by_name = {tool["name"]: tool for tool in WRITE_TOOLS + LOCAL_TOOLS}
    steps = _build_steps(
        [
            {"step_id": "step1", "tool": "local_write_file",
             "arguments": {"path": "public/index.html"}},
            {"step_id": "step2", "tool": "local_read_file",
             "arguments": {"path": "public/index.html"}, "depends_on": ["step1"]},
        ],
        by_name,
        strict=False,
    )

    assert steps == []


def test_patch_with_descriptive_placeholder_in_edits_is_dropped():
    plan = build_plan(
        "读取桌面项目文件并修改说明",
        WRITE_TOOLS + LOCAL_TOOLS,
        _planner([
            {"step_id": "step1", "tool": "local_read_file", "arguments": {"path": "public/index.html"}},
            {"step_id": "step2", "tool": "local_apply_patch",
             "arguments": {
                 "path": "public/index.html",
                 "edits": [{"old": "{step1.content 中出错的那一行}", "new": "修正后的代码"}],
             },
             "depends_on": ["step1"]},
        ]),
    )

    assert [step.tool for step in plan.steps] == ["local_read_file"]


def test_write_with_descriptive_placeholder_content_is_dropped():
    plan = build_plan(
        "读取桌面项目文件并修改说明",
        WRITE_TOOLS + LOCAL_TOOLS,
        _planner([
            {"step_id": "step1", "tool": "local_read_file", "arguments": {"path": "public/index.html"}},
            {"step_id": "step2", "tool": "local_write_file",
             "arguments": {
                 "path": "public/index.html",
                 "content": "{由 step1 读取的完整 HTML 原文派生，仅修正减号处理器，保持其余内容}",
             },
             "depends_on": ["step1"]},
        ]),
    )

    assert [step.tool for step in plan.steps] == ["local_read_file"]

"""本机文件搜索：查询词与意图判定。

来自一次真实运行：「desktop分析项目」被规划成
``local_search_files {"query": "desktop分析项目"}`` → 0 命中，
模型据此回答「没有检索到 desktop 目录」，还顺带规划了一个无关的 CRM 报表工具。
这里固定两条规则：

* 搜索工具的 query 只应该是文件名/关键字，不是整句问题；
* 点名了目录/工程并问「分析/结构/技术栈」时，工具池收窄到本机只读工具。
"""
from __future__ import annotations

from services.agent_runtime.planner import build_plan
from services.agent_runtime.tool_selector import build_arguments, is_usable_query, search_query
from services.api.routers.agent import (
    _ensure_root_listing,
    _is_local_file_request,
    _looks_like_tool_payload,
    _redirect_file_tool,
)
from services.agent_runtime.orchestrator import Plan, PlanStep

SEARCH_TOOL = {
    "name": "local_search_files",
    "enabled": True,
    "description": "按文件名搜索工作区文件",
    "input_schema": {
        "type": "object",
        "properties": {"path": {"type": "string"}, "query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    },
}

LIST_TOOL = {
    "name": "local_list_dir",
    "enabled": True,
    "description": "列出工作区目录",
    "input_schema": {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": [],
        "additionalProperties": False,
    },
}

READ_TOOL = {
    "name": "local_read_file",
    "enabled": True,
    "description": "读取工作区文件",
    "input_schema": {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
        "additionalProperties": False,
    },
}


def test_search_query_extracts_the_file_name_not_the_sentence():
    assert search_query("desktop分析项目") == "desktop"
    assert search_query("帮我看一下 desktop/src-tauri 的配置") == "desktop/src-tauri"
    assert search_query("读取 desktop/package.json，告诉我前端框架") == "desktop/package.json"


def test_search_query_strips_intent_words_for_pure_chinese():
    assert search_query("查看一下需求说明") == "需求说明"


def test_build_arguments_uses_the_keyword_for_file_search_only():
    arguments = build_arguments(SEARCH_TOOL, "desktop分析项目")
    assert arguments["query"] == "desktop"

    generic = {
        "name": "knowledge_search",
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    }
    # 知识库检索需要完整问题，不能被关键词化。
    assert build_arguments(generic, "年假怎么申请？")["query"] == "年假怎么申请？"


def test_plan_rewrites_a_whole_sentence_query():
    plan = build_plan(
        "desktop分析项目",
        [SEARCH_TOOL, LIST_TOOL],
        lambda question, schemas: [
            {"step_id": "step1", "tool": "local_search_files",
             "arguments": {"query": "desktop分析项目"}},
        ],
    )

    assert [step.tool for step in plan.steps] == ["local_search_files"]
    assert plan.steps[0].arguments["query"] == "desktop"


def test_short_keyword_queries_are_left_alone():
    plan = build_plan(
        "找 tsconfig.json",
        [SEARCH_TOOL, LIST_TOOL],
        lambda question, schemas: [
            {"step_id": "step1", "tool": "local_search_files",
             "arguments": {"query": "tsconfig.json"}},
        ],
    )
    assert plan.steps[0].arguments["query"] == "tsconfig.json"


def test_named_project_analysis_is_a_local_file_request():
    assert _is_local_file_request("desktop分析项目") is True
    assert _is_local_file_request("帮我看下 desktop 的目录结构") is True
    assert _is_local_file_request("读取 desktop/package.json") is True


def test_unrelated_or_business_analysis_stays_out_of_local_tools():
    assert _is_local_file_request("分析客户项目的续约风险") is False
    assert _is_local_file_request("贴息政策有哪些？") is False
    assert _is_local_file_request("介绍一下你自己") is False


def test_listing_a_file_becomes_reading_it():
    plan = build_plan(
        "desktop分析项目",
        [SEARCH_TOOL, LIST_TOOL, READ_TOOL],
        lambda question, schemas: [
            {"step_id": "step1", "tool": "local_search_files", "arguments": {"query": "desktop"}},
            {"step_id": "step2", "tool": "local_list_dir",
             "arguments": {"path": ".trae/documents/web-desktop-layout-optimization.md"},
             "depends_on": ["step1"]},
        ],
    )

    # 列目录拿到文件路径没有意义：改走读文件，避免 "is not a directory" 白跑一轮。
    assert [step.tool for step in plan.steps] == ["local_search_files", "local_read_file"]
    assert plan.steps[1].arguments["path"].endswith("web-desktop-layout-optimization.md")
    assert plan.steps[1].arguments["__schema__"]["required"] == ["path"]


def test_real_directory_paths_are_not_rewritten():
    plan = build_plan(
        "列出 desktop 目录",
        [SEARCH_TOOL, LIST_TOOL, READ_TOOL],
        lambda question, schemas: [
            {"step_id": "step1", "tool": "local_list_dir", "arguments": {"path": "desktop"}},
        ],
    )
    assert plan.steps[0].tool == "local_list_dir"


def test_dispatch_redirects_a_file_path_away_from_list_dir():
    step = PlanStep(step_id="step3", tool="local_list_dir", arguments={"path": "desktop/package.json"})
    _redirect_file_tool(step, {"path": "desktop/package.json"}, {"local_list_dir", "local_read_file"})
    assert step.tool == "local_read_file"


def test_dispatch_keeps_list_dir_for_directories_and_when_read_is_unavailable():
    directory = PlanStep(step_id="s1", tool="local_list_dir", arguments={"path": "desktop"})
    _redirect_file_tool(directory, {"path": "desktop"}, {"local_list_dir", "local_read_file"})
    assert directory.tool == "local_list_dir"

    no_read = PlanStep(step_id="s2", tool="local_list_dir", arguments={"path": "a.md"})
    _redirect_file_tool(no_read, {"path": "a.md"}, {"local_list_dir"})
    assert no_read.tool == "local_list_dir"


def test_raw_tool_json_is_not_treated_as_an_answer():
    assert _looks_like_tool_payload('{"bytes": 646, "content": "{\\"compilerOptions\\": {}}"}') is True
    assert _looks_like_tool_payload('{"results": [{"path": "a.md"}]}') is True
    assert _looks_like_tool_payload("desktop 是 Tauri 项目，核心脚本在 package.json 里。") is False
    assert _looks_like_tool_payload("") is False


def test_search_root_that_is_a_file_is_dropped_instead_of_failing():
    step = PlanStep(step_id="s3", tool="local_search_files", arguments={"path": ".trae/doc.md", "query": "package.json"})
    arguments = {"path": ".trae/doc.md", "query": "package.json"}
    _redirect_file_tool(step, arguments, {"local_search_files"})

    assert step.tool == "local_search_files"
    # 搜索根必须是目录：去掉它，回到工作区根按 query 搜，而不是报 is not a directory。
    assert arguments == {"query": "package.json"}


def test_search_root_directory_is_kept():
    step = PlanStep(step_id="s4", tool="local_search_files", arguments={"path": "desktop", "query": "package.json"})
    arguments = {"path": "desktop", "query": "package.json"}
    _redirect_file_tool(step, arguments, {"local_search_files"})
    assert arguments == {"path": "desktop", "query": "package.json"}


def test_garbage_query_is_rejected_and_derived_from_the_question():
    # 真实截图里的搜索词：文件正文被转义后的残片。
    garbage = "60.0)" + chr(92) * 3 + "n"

    plan = build_plan(
        "engines分析项目",
        [SEARCH_TOOL, LIST_TOOL, READ_TOOL],
        lambda question, schemas: [
            {"step_id": "step1", "tool": "local_search_files", "arguments": {"query": garbage}},
        ],
    )
    # 转义残片搜不到东西：改成问题里的关键词，而不是白跑一轮。
    assert [step.tool for step in plan.steps] == ["local_search_files"]
    assert plan.steps[0].arguments["query"] == "engines"


def test_query_that_cannot_be_repaired_drops_the_step():
    garbage = chr(92) * 2 + chr(34) + ")"

    class Planner:
        def __call__(self, question, schemas):
            return [{"step_id": "step1", "tool": "local_search_files",
                     "arguments": {"query": garbage}}]

    plan = build_plan("？？？", [SEARCH_TOOL], Planner(), deterministic_fallback=False)
    assert plan.steps == []


def test_is_usable_query_thresholds():
    assert is_usable_query("engines") is True
    assert is_usable_query("package.json") is True
    assert is_usable_query("60.0)" + chr(92) * 3 + "n") is False
    assert is_usable_query("a") is False


def test_local_file_plan_gets_a_root_listing_first():
    plan = build_plan(
        "engines分析项目",
        [SEARCH_TOOL, LIST_TOOL, READ_TOOL],
        lambda question, schemas: [
            {"step_id": "step1", "tool": "local_search_files", "arguments": {"query": "package.json"}},
        ],
    )
    _ensure_root_listing(plan, "engines分析项目", [SEARCH_TOOL, LIST_TOOL, READ_TOOL])

    assert [step.tool for step in plan.steps] == ["local_list_dir", "local_search_files"]
    assert plan.steps[0].arguments["path"] == "."


def test_existing_listing_is_not_duplicated_and_non_file_questions_are_ignored():
    plan = build_plan(
        "desktop分析项目",
        [LIST_TOOL],
        lambda question, schemas: [{"step_id": "step1", "tool": "local_list_dir", "arguments": {"path": "."}}],
    )
    _ensure_root_listing(plan, "desktop分析项目", [LIST_TOOL])
    assert len(plan.steps) == 1

    chat_plan = Plan(steps=[], question="贴息政策有哪些？")
    _ensure_root_listing(chat_plan, "贴息政策有哪些？", [LIST_TOOL])
    assert chat_plan.steps == []

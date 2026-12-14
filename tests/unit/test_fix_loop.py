"""BRT-13：修复闭环的 verdict 解析与确定性任务图（纯内存，不需要数据库）。"""
from __future__ import annotations

import json

import pytest

from services.agent_runtime import fix_loop
from services.agent_runtime import team as team_runtime

VERDICT = {
    "schemaVersion": "1.0",
    "summary": "登录页验收：1 项 FAIL",
    "checks": [
        {"id": "c1", "title": "登录成功跳转", "verdict": "PASS",
         "evidence": {"artifact_ids": ["art-1"], "status_codes": [200], "steps": [1, 2]}},
        {"id": "c2", "title": "错误密码提示", "verdict": "FAIL",
         "evidence": {"artifact_ids": ["art-2", "art-3"], "status_codes": [500], "steps": [3]},
         "failure_summary": "提交错误密码后返回 500，页面显示空白",
         "fix_suggestion": "登录接口对 401 分支缺少异常处理",
         "repro": "打开 /login，输入错误密码提交"},
    ],
}


def test_parse_verdict_keeps_only_failed_items_for_dispatch():
    verdict = fix_loop.parse_verdict(json.dumps(VERDICT, ensure_ascii=False))
    assert verdict["summary"] == "登录页验收：1 项 FAIL"
    assert len(verdict["checks"]) == 2
    assert [check["id"] for check in verdict["failed"]] == ["c2"]


@pytest.mark.parametrize("payload", [
    "not json",
    json.dumps({"checks": []}),
    json.dumps({"checks": [{"id": "c1", "verdict": "MAYBE"}]}),
    json.dumps({"checks": [{"id": "c1", "verdict": "FAIL"}]}),  # FAIL 缺 failure_summary
    json.dumps({"checks": [{"id": "c1", "verdict": "PASS"}]}),  # 无 FAIL 项
    json.dumps({"summary": "没有 checks"}),
    json.dumps([{"id": "c1", "verdict": "FAIL", "failure_summary": "x"}]),  # 顶层非对象
])
def test_invalid_verdicts_are_rejected(payload):
    with pytest.raises(fix_loop.FixLoopError):
        fix_loop.parse_verdict(payload)


def test_build_fix_tasks_forms_serial_graph_bound_to_member_ids():
    verdict = fix_loop.parse_verdict(json.dumps(VERDICT, ensure_ascii=False))
    tasks = fix_loop.build_fix_tasks(
        verdict, qa_run_id="run-qa-1",
        coder_agent_id="agent-coder", qa_agent_id="agent-qa",
    )
    assert [task["task_key"] for task in tasks] == ["fix", "regression"]
    assert tasks[0]["agent"] == "agent-coder"
    assert tasks[1]["agent"] == "agent-qa"
    assert tasks[1]["depends_on"] == ["fix"]
    # FAIL 项的证据与建议注入两条指令；PASS 项不进入修复范围。
    assert "art-2" in tasks[0]["instruction"]
    assert "401 分支" in tasks[0]["instruction"]
    assert "run-qa-1" in tasks[0]["instruction"] and "run-qa-1" in tasks[1]["instruction"]
    assert "登录成功跳转" not in tasks[0]["instruction"]


def test_fix_tasks_pass_team_normalisation_and_leveling():
    verdict = fix_loop.parse_verdict(json.dumps(VERDICT, ensure_ascii=False))
    tasks = fix_loop.build_fix_tasks(
        verdict, qa_run_id="run-qa-1",
        coder_agent_id="agent-coder", qa_agent_id="agent-qa",
    )
    members = [
        {"id": "agent-qa", "name": "Browser QA", "description": "验收"},
        {"id": "agent-coder", "name": "Workspace Coder", "description": "编码"},
    ]
    normalised = team_runtime.normalise_tasks(tasks, members, 6)
    assert [task["agent_id"] for task in normalised] == ["agent-coder", "agent-qa"]
    # 修复与回归必须串行：回归依赖修复摘要。
    assert [len(level) for level in team_runtime.task_levels(normalised)] == [1, 1]


def test_generated_regression_instruction_is_browser_qa_not_a_coding_task():
    """回归指令包含 FAIL 的 HTML 路径和“修复”摘要，不能因此被编码前置门禁拒绝。"""
    from services.agent_runtime.run.helpers import (
        _explicit_tool_request, _is_code_change_request, _is_local_file_request,
    )

    verdict = fix_loop.parse_verdict(json.dumps(VERDICT, ensure_ascii=False))
    tasks = fix_loop.build_fix_tasks(
        verdict, qa_run_id="run-qa-1",
        coder_agent_id="agent-coder", qa_agent_id="agent-qa",
    )
    regression = tasks[1]["instruction"]
    assert _is_code_change_request(regression) is False
    assert _is_local_file_request(regression) is False
    assert "第一轮的初始计划仅包含 browser_task_create 这一个步骤" in regression
    assert "verdict 只能是字符串 PASS 或 FAIL" in regression
    assert "不能写“计数：1”" in regression
    assert '例如 "1"' in regression
    assert "每个产物的主键字段是 `id`" in regression
    assert "artifact_read 的参数名才是 `artifact_id`" in regression
    assert "`{{step3.artifacts.0.id}}`" in regression
    assert "不能是空对象 {}" in regression
    tools = [
        {"name": name}
        for name in (
            "browser_task_create", "browser_task_get_result",
            "artifact_list", "artifact_read", "publish_artifact",
        )
    ]
    assert _explicit_tool_request(regression, tools) == []


def test_many_failed_items_are_capped_and_instruction_bounded():
    payload = {
        "schemaVersion": "1.0",
        "checks": [
            {"id": f"c{index}", "title": f"点{index}", "verdict": "FAIL",
             "failure_summary": "失败" * 2000, "repro": "复现" * 2000}
            for index in range(30)
        ],
    }
    verdict = fix_loop.parse_verdict(json.dumps(payload, ensure_ascii=False))
    assert len(verdict["failed"]) == fix_loop.MAX_FAILED_ITEMS
    tasks = fix_loop.build_fix_tasks(
        verdict, qa_run_id="run-x", coder_agent_id="c", qa_agent_id="q",
    )
    assert all(len(task["instruction"]) <= 6000 for task in tasks)


def test_fix_loop_backlink_event_maps_without_changing_run_status():
    """回链事件进入执行时间线，但不把已终态的 QA run 状态改写。"""
    from services.api.execution_events import PERSISTED, map_event

    assert "fix_loop_started" in PERSISTED
    mapped = map_event(
        {"type": "fix_loop_started", "team_run_id": "team-1", "team_id": "t-1",
         "failed_checks": ["c2"]},
        "run-qa", 7, "team",
    )
    assert mapped is not None
    event_type, _status, index_status, payload = mapped
    assert event_type == "execution.fix_loop.started"
    assert index_status is None
    assert payload["team_run_id"] == "team-1"
    assert payload["failed_checks"] == ["c2"]


def test_load_team_run_parses_string_jsonb_dependencies():
    """驱动以字符串返回 jsonb 时，视图不得把 depends_on 拆成单字符。"""

    class FakeDb:
        def execute(self, _sql, params):
            run = {"id": "r1", "tasks": None}
            if "agent_team_runs" in _sql or "WHERE id=?" in _sql:
                return _Rows([run])
            return _Rows([{
                "id": "x1", "task_key": "regression", "depends_on": '["fix"]',
                "agent_id": "a2", "status": "SUCCEEDED", "child_run_id": None,
                "result_summary": "", "error": "", "title": "", "instruction": "",
                "started_at": None, "completed_at": None,
            }])

    class _Rows:
        def __init__(self, rows):
            self._rows = rows

        def fetchone(self):
            return self._rows[0] if self._rows else None

        def fetchall(self):
            return self._rows

    view = team_runtime.load_team_run(FakeDb(), "tenant", "r1")
    assert view["tasks"][0]["depends_on"] == ["fix"]


def test_regression_requires_all_original_checks_and_fresh_evidence():
    source = fix_loop.parse_verdict(json.dumps(VERDICT))
    checks = [{"id": key, "verdict": "PASS", "evidence": {"artifact_ids": ["new"]}}
              for key in ("c1", "c2")]

    def validate(items):
        return fix_loop.validate_regression(source, json.dumps({"checks": items}))

    assert validate(checks) == ["new"]
    for invalid in [
        checks[1:], checks + checks, VERDICT["checks"],
        [checks[0], dict(checks[1], evidence={})],
        [checks[0], dict(checks[1], evidence={"artifact_ids": ["art-2"]})],
    ]:
        with pytest.raises(fix_loop.FixLoopError):
            validate(invalid)

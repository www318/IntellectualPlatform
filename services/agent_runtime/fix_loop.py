"""BRT-13：Browser QA 修复闭环的确定性编排逻辑。

QA run 终态前把验收结论发布为 ``qa-verdict`` artifact（schema 见
``presets.BROWSER_QA`` 提示词）。本模块只做两件纯函数级别的事：

1. ``parse_verdict``：解析并校验 verdict JSON——结构不合法、FAIL 项缺
   失败现象、或没有任何 FAIL 项时拒绝（修复闭环没有输入）；
2. ``build_fix_tasks``：把 FAIL 项收敛成 Team 的确定性任务图
   （t1 Workspace Coder 修复 → t2 Browser QA 回归验证），交给
   ``team.execute_team_run(planned_tasks=...)``，不经过 LLM 分解。

安全不变量沿用 Team 层：子 run 走成员 Agent 自身的工具绑定与逐次审批链
（Coder 的写入/命令是 HIGH 工具，绝不因闭环而放宽）；委派链的
MEDIUM 天花板不适用于本路径——修复 run 是 Team 子任务，不是委派子 run。
"""
from __future__ import annotations

import json
from typing import Any

#: verdict artifact 的固定分组键（publish_artifact name 的 slug）。
VERDICT_ARTIFACT_KEY = "qa-verdict"
VERDICT_SCHEMA_VERSION = "1.0"

#: 单条指令注入上限：防止超大 verdict 挤占子 run 的上下文预算。
MAX_FIELD_CHARS = 2000
MAX_FAILED_ITEMS = 12


class FixLoopError(ValueError):
    """verdict 不可用（非法 JSON、schema 不符、无 FAIL 项）。"""


def parse_verdict(content: str, *, require_failure: bool = True) -> dict[str, Any]:
    """解析 QA verdict 正文并返回 ``{summary, checks, failed}``。

    校验是保守的：字段缺失即拒绝，而不是猜默认值——修复工作项的
    输入必须来自 QA Agent 的真实结论。
    """
    try:
        payload = json.loads(content)
    except (TypeError, ValueError) as error:
        raise FixLoopError(f"qa-verdict 不是合法 JSON：{error}") from error
    if not isinstance(payload, dict):
        raise FixLoopError("qa-verdict 顶层必须是 JSON 对象")
    raw_checks = payload.get("checks")
    if not isinstance(raw_checks, list) or not raw_checks:
        raise FixLoopError("qa-verdict 缺少 checks 数组")
    checks: list[dict[str, Any]] = []
    for index, item in enumerate(raw_checks):
        if not isinstance(item, dict):
            raise FixLoopError(f"checks[{index}] 必须是 JSON 对象")
        verdict = str(item.get("verdict") or "").strip().upper()
        if verdict not in {"PASS", "FAIL"}:
            raise FixLoopError(f"checks[{index}] 的 verdict 只能是 PASS 或 FAIL")
        check_id = str(item.get("id") or f"c{index + 1}")[:64]
        evidence = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
        entry = {
            "id": check_id,
            "title": str(item.get("title") or check_id)[:200],
            "verdict": verdict,
            "evidence": evidence,
            "failure_summary": str(item.get("failure_summary") or "")[:MAX_FIELD_CHARS],
            "fix_suggestion": str(item.get("fix_suggestion") or "")[:MAX_FIELD_CHARS],
            "repro": str(item.get("repro") or "")[:MAX_FIELD_CHARS],
        }
        if verdict == "FAIL" and not entry["failure_summary"]:
            raise FixLoopError(f"FAIL 项 {check_id} 缺少 failure_summary")
        checks.append(entry)
    failed = [check for check in checks if check["verdict"] == "FAIL"]
    if len({check["id"] for check in checks}) != len(checks):
        raise FixLoopError("验收点 id 重复")
    if require_failure and not failed:
        raise FixLoopError("verdict 中没有 FAIL 项，无需修复闭环")
    return {
        "summary": str(payload.get("summary") or "")[:1000],
        "checks": checks,
        "failed": failed[:MAX_FAILED_ITEMS],
    }


def _artifact_ids(check: dict[str, Any]) -> list[str]:
    evidence = check.get("evidence") or {}
    ids = evidence.get("artifact_ids")
    if not isinstance(ids, list):
        return []
    return [str(value) for value in ids if str(value).strip()][:20]


def _render_failed_items(failed: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for check in failed:
        lines.append(f"- [{check['id']}] {check['title']}")
        lines.append(f"  失败现象：{check['failure_summary']}")
        ids = _artifact_ids(check)
        if ids:
            lines.append(f"  证据 artifact：{', '.join(ids)}")
        if check["fix_suggestion"]:
            lines.append(f"  QA 修复建议：{check['fix_suggestion']}")
        if check["repro"]:
            lines.append(f"  复现方式：{check['repro']}")
    return "\n".join(lines)


def build_fix_tasks(
    verdict: dict[str, Any],
    *,
    qa_run_id: str,
    coder_agent_id: str,
    qa_agent_id: str,
) -> list[dict[str, Any]]:
    """FAIL 结论 → Team 确定性任务图（t1 修复 → t2 回归验证）。

    ``agent`` 直接给成员 id（``normalise_tasks`` 支持按 id 解析），
    避免按名称解析失败时静默回落到第一个成员。
    """
    items = _render_failed_items(verdict["failed"])
    fix_instruction = (
        f"你是修复编码 Agent。Browser QA（源 run：{qa_run_id}）验收发现以下 FAIL 项，"
        "请在用户授权的工作区内修复：\n"
        f"{items}\n"
        "要求：先用只读工具定位相关代码，再用 local_apply_patch / local_write_file "
        "实际落盘（每次写入与命令都走审批流程）；修复后尽量用 local_run_command "
        "做本地验证。小范围修改优先用 local_apply_patch，old/new 必须是文件中"
        "真实存在的原文和完整替换文本；local_write_file 的 content 必须是完整"
        "逐字的目标文件内容。绝不能在 content 或 new 中写“基于上一步读到的内容”"
        "之类的说明、摘要或占位文字。不要声称修改了实际未写入的文件。\n"
        "输出：实际改动文件清单、关键差异、本地验证结果。"
    )[:6000]
    acceptance = "、".join(f"{c['id']} ({c['title']})" for c in verdict["checks"])
    regression_instruction = (
        "本次是只读网页浏览器回归验收，不做互联网检索，不修改代码或任何文件。\n"
        f"你是回归验证 QA Agent。编码 Agent 已针对源验收 run（{qa_run_id}）的 "
        "FAIL 项完成修复（修复摘要见上方依赖任务摘要）。请重新验证以下验收点：\n"
        f"保留原 id 并重测全部项目：{acceptance}。每项引用本次运行的新浏览器证据。\n"
        "工作方式：为每个验收点创建新的浏览器任务（优先 provider=chrome_devtools，"
        "逐次审批），读取新证据（artifact_list / artifact_read）交叉验证；"
        "完成后用 publish_artifact 发布新的 qa-verdict（name=qa-verdict，"
        "schema 与首次验收一致）。\n"
        "操作提示：Chrome 的 ref 每次 read_page 后会变化；click 的 ref 必须写稳定的"
        "名称形式 name:<可访问名>（如 name:加一、name:减一、name:重置），不要沿用"
        "快照 UID。verify 的 contains 只写快照里实际存在的连续原文。本页面文本中"
        "「计数：」与数字是两个独立节点，**不能写“计数：1”**（必失败并中止任务）；"
        "数字验证只写带英文双引号的数字本身，例如 \"1\"。不要先写一个错误 verify "
        "再补一个正确 verify，失败步会计入连续失败上限并提前中止。\n"
        # 注意不要写成“只调用/只用 <tool>”：_explicit_tool_request 会把整个
        # 子 run 的工具池收窄成那两个被点名的工具，后续轮次就看不到
        # browser_task_get_result / artifact_list / artifact_read 了。
        "分轮发布结论：第一轮的初始计划仅包含 browser_task_create 这一个步骤"
        "（同一计划不得写 publish_artifact）；审批恢复并成功后，下一轮必须调用 "
        "browser_task_get_result 取得终态，再下一轮应通过 publish_artifact "
        "发布新的 qa-verdict。"
        "每个 check 的 verdict 只能是字符串 PASS 或 FAIL，"
        "不能写“待判定”或“见结果”等文字；PASS 时 failure_summary 可留空；"
        "artifact_ids 必须使用本轮真实 artifact id，不能保留 {step..} 占位符。\n"
        "读取证据参数：artifact_list 结果中每个产物的主键字段是 `id`（不是 "
        "artifact_id）；artifact_read 的参数名才是 `artifact_id`，必须填观察到的"
        "真实 id。artifact_read 的参数不能是空对象 {}。"
        "同轮后续步骤可以写 `{{step3.artifacts.0.id}}` 这类占位符（把 step3 换成"
        "当前计划里 artifact_list 的 step id；占位符里必须用 `.id` 字段）；"
        "publish_artifact 的 content 字符串里的 artifact_ids 也要填真实 UUID，"
        "或用上述 `{{...artifacts.0.id}}` 占位符。\n"
        f"失败记录：{items}\n"
        "输出：逐条对比结论（原 FAIL → 现 PASS/FAIL），引用新证据 artifact id；"
        "无法执行时如实说明，不得编造结果。"
    )[:6000]
    return [
        {
            "task_key": "fix",
            "title": f"修复 QA FAIL 项（源 run {qa_run_id[:8]}）"[:200],
            "instruction": fix_instruction,
            "agent": coder_agent_id,
            "depends_on": [],
        },
        {
            "task_key": "regression",
            "title": f"回归验证修复结果（源 run {qa_run_id[:8]}）"[:200],
            "instruction": regression_instruction,
            "agent": qa_agent_id,
            "depends_on": ["fix"],
        },
    ]

def validate_regression(source: dict, content: str) -> list[str]:
    """Only a complete rerun with fresh evidence can close a fix."""
    current = parse_verdict(content, require_failure=False)
    if current["failed"]:
        raise FixLoopError("回归未通过：" + ", ".join(c["id"] for c in current["failed"]))
    if {c["id"] for c in current["checks"]} != {c["id"] for c in source["checks"]}:
        raise FixLoopError("回归验收点与源 QA 不一致")
    previous = {key for check in source["checks"] for key in _artifact_ids(check)}
    evidence = set()
    for check in current["checks"]:
        ids = _artifact_ids(check)
        if not ids or previous.intersection(ids):
            raise FixLoopError(f"回归项 {check['id']} 缺少新证据")
        evidence.update(ids)
    return sorted(evidence)

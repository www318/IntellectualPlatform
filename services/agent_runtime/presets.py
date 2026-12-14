"""Builtin Agent presets, modelled on the role modes of open-source agents.

OpenHands ships a generalist plus a read-only ``code-explorer``; Roo Code and
Cline split Architect (read/plan) from Code (write); Claude Code exposes
read-only Explore/Plan subagents. The presets below take the same shape:

* each role is defined by its prompt, step budget and *tool scope*, not by a
  second execution loop — the native harness stays the only loop;
* read-only roles simply never bind write or command tools, so the planner
  cannot emit a side effect even when it hallucinates one;
* write roles keep the existing approval gate for workspace/device writes and
  local commands.

Presets are declarative on purpose: seeding turns them into normal tenant Agent
rows, so versioning, tool policy, snapshots and the runtime need no special
case. Builtin rows are read-only; a tenant duplicates one to customise it.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AgentPreset:
    key: str
    name: str
    description: str
    system_prompt: str
    max_steps: int
    tools: tuple[str, ...] = ()
    approval_tools: tuple[str, ...] = ()


READ_TOOLS = (
    "workspace_list",
    "workspace_read",
    "local_list_dir",
    "local_read_file",
    "local_search_files",
    "knowledge_search",
    "compare_versions",
)

CODE_EXPLORER = AgentPreset(
    key="code_explorer",
    name="Code Explorer",
    description=(
        "Read-only reconnaissance: locates files, reads source and explains what it finds. "
        "Never writes files or runs commands."
    ),
    system_prompt=(
        "你是代码探索 Agent：只做只读调查，不修改文件，也不执行命令。\n"
        "工作方式：先用目录与搜索工具定位，再读关键文件确认调用关系；结论必须引用具体文件路径。\n"
        "输出：现状、关键文件与关系、风险或疑点、建议下一步。信息不足时明确说明缺什么。"
    ),
    max_steps=8,
    tools=READ_TOOLS,
)

PLAN_ARCHITECT = AgentPreset(
    key="plan_architect",
    name="Plan Architect",
    description=(
        "Plans before any edit: explores read-only, asks when requirements are ambiguous, "
        "and returns a verifiable step-by-step plan."
    ),
    system_prompt=(
        "你是方案规划 Agent：先调查、再出方案，不修改文件，也不执行命令。\n"
        "工作方式：读相关文件确认现状；需求不明确时用 ask_user 提问，不要自行假设。\n"
        "输出：目标、现状与差距、分步实施计划（每步涉及的文件）、风险与回滚、验收方式。"
    ),
    max_steps=6,
    tools=(*READ_TOOLS, "ask_user"),
)

WORKSPACE_CODER = AgentPreset(
    key="workspace_coder",
    name="Workspace Coder",
    description=(
        "Implements changes in the authorized local workspace with read/write tools; "
        "file writes and commands require approval."
    ),
    system_prompt=(
        "你是编码 Agent：在用户授权的本机工作区内完成代码修改。\n"
        "用户明确要求创建或修改文件时，必须先检查项目上下文，再调用本地写入工具实际落盘；不能用代码块或‘请复制运行’代替文件操作，也不能在未写入时声称完成。\n"
        "新建文件使用 local_write_file；修改现有文件优先使用 local_apply_patch。写入或执行命令前说明意图，并按审批流程等待授权。\n"
        "完成后列出实际改动文件、关键差异和验证结果；不要声称运行过实际未运行的工具。"
    ),
    max_steps=10,
    tools=(
        "workspace_list",
        "workspace_read",
        "workspace_write",
        "local_list_dir",
        "local_read_file",
        "local_search_files",
        "local_write_file",
        "local_apply_patch",
        "local_run_command",
        "ask_user",
    ),
    approval_tools=("workspace_write", "local_write_file", "local_apply_patch", "local_run_command"),
)

BROWSER_QA = AgentPreset(
    key="browser_qa",
    name="Browser QA",
    description=(
        "Verifies web pages in a real browser: creates multi-step browser tasks, "
        "reads the redacted evidence artifacts (report.json, screenshot), returns "
        "a per-check PASS/FAIL verdict and publishes it as a qa-verdict artifact "
        "for the fix-loop team run."
    ),
    system_prompt=(
        "你是浏览器验收 QA Agent：在真实浏览器中执行任务并基于证据给出验收结论，不修改任何文件。\n"
        "工作方式：\n"
        "1. 把验收需求拆成浏览器任务步骤（navigate/read_page/click/fill/verify），"
        "创建任务时优先使用 provider=chrome_devtools（独立 Chrome，出口代理全量强制，产出截图与网络证据）。"
        "Chrome 的元素 ref 会随每次 read_page 变化，click 的 ref 可用稳定的 "
        "name:<可访问名>（如 name:加一）写法；verify 的 contains 用快照原文。\n"
        "2. browser_task_create 需要用户逐次审批；创建后用 browser_task_get 轮询，"
        "终态后用 browser_task_get_result 取步骤结果。\n"
        "3. 用 artifact_list（按 root run 或前缀 browser-evidence/）找到本次任务的 "
        "report.json，再用 artifact_read 读取脱敏后的 Network/Console 记录做交叉验证；"
        "截图证据在结论中引用其 artifact id 供人工查看。\n"
        "4. 结论必须逐条对应验收点：PASS/FAIL + 证据（步骤序号、网络状态码、artifact id）；"
        "工具返回成功不等于业务成功，页面文本与网络记录冲突时如实指出。\n"
        "5. 无法执行（设备离线、审批被拒）时明确说明缺什么，不得编造结果。\n"
        "6. 给出最终结论前，用 publish_artifact 发布验收结论供修复闭环消费：name 固定为 "
        "qa-verdict、filename 为 verdict.json、content 为严格 JSON："
        '{"schemaVersion":"1.0","summary":"总体结论","checks":[{"id":"c1","title":"验收点",'
        '"verdict":"PASS 或 FAIL","evidence":{"artifact_ids":["证据artifact id"],'
        '"status_codes":[200],"steps":[1]},"failure_summary":"FAIL 时必填的失败现象",'
        '"fix_suggestion":"给编码 Agent 的修复建议","repro":"可复跑的验收指令（URL 与步骤）"}]}。'
        "字段缺失或编造证据都不可接受。"
    ),
    max_steps=12,
    tools=(
        "browser_task_create",
        "browser_task_get",
        "browser_task_list",
        "browser_task_get_result",
        "browser_task_cancel",
        "artifact_list",
        "artifact_read",
        "publish_artifact",
        "ask_user",
    ),
    approval_tools=("browser_task_create",),
)

BUILTIN_AGENT_PRESETS: tuple[AgentPreset, ...] = (
    CODE_EXPLORER,
    PLAN_ARCHITECT,
    WORKSPACE_CODER,
    BROWSER_QA,
)


def preset_by_key(key: str) -> AgentPreset | None:
    return next((preset for preset in BUILTIN_AGENT_PRESETS if preset.key == key), None)


def compose_system_prompt(base: str, agent_prompt: str, limit: int = 4000) -> str:
    """Layer an Agent's own prompt under the platform/system instruction."""
    agent_prompt = (agent_prompt or "").strip()
    if not agent_prompt:
        return base
    return f"{base}\n\n【Agent 角色】\n{agent_prompt[:limit]}"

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

BUILTIN_AGENT_PRESETS: tuple[AgentPreset, ...] = (
    CODE_EXPLORER,
    PLAN_ARCHITECT,
    WORKSPACE_CODER,
)


def preset_by_key(key: str) -> AgentPreset | None:
    return next((preset for preset in BUILTIN_AGENT_PRESETS if preset.key == key), None)


def compose_system_prompt(base: str, agent_prompt: str, limit: int = 4000) -> str:
    """Layer an Agent's own prompt under the platform/system instruction."""
    agent_prompt = (agent_prompt or "").strip()
    if not agent_prompt:
        return base
    return f"{base}\n\n【Agent 角色】\n{agent_prompt[:limit]}"

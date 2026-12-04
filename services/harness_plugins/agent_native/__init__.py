"""Builtin native Agent plugin.

The plugin owns the one thing that is specific to the built-in loop: how a
``RunRequest`` becomes a plan through the kernel engine, plus the ``ask_user``
plan normalisation and the direct-answer prompt. Execution, persistence and the
question pause stay in the facade, so this module never imports the API routers
or the database.

``ask_user`` is normalised here because only this runtime knows that a resumed
run replays its stored plan instead of planning again: an ask_user-only plan
would park the run forever and echo the answer as the conclusion.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from services.agent_runtime.orchestrator import Plan
from services.agent_runtime.planner import Planner, build_plan
from services.harness_kernel import (
    Capability,
    CapabilityType,
    HarnessEngine,
    LifecycleScope,
    PlanResult,
    PluginManifest,
    PluginTrust,
    RunBindings,
    RunRequest,
)

PLUGIN_KEY = "ipx.agent.native"
ASK_USER = "ask_user"

DIRECT_ANSWER_PROMPT = (
    "你是 IPX Agent，企业智能助手。直接、简洁地回答用户的问题。"
    "如果问题超出你的知识，明确说明不知道；不要反问，也不要把用户的问题原样复述。\n"
    "格式要求：第一句先给结论，再补充必要细节；用短段落，只有并列项才用「-」列表，"
    "每项一句话；不要输出 [web-001] 这类原始引用编号，来源由界面单独展示；"
    "路径、命令、字段名用行内代码；不要用空泛的开场白或结束语。\n"
    "结构化：并列维度达到三项及以上时，用「## 小标题 + 短列表」分段，不要挤成一整段；"
    "列表项写成「- **名称**：一句话说明」；字段对照（名称/版本/作用）用表格；"
    "命令与示例代码放进标注语言的代码块。整段只允许一个一级结论，不要重复粘贴原文。"
)

MANIFEST = PluginManifest(
    key=PLUGIN_KEY,
    name="Native Agent",
    version="1.0.0",
    trust=PluginTrust.BUILTIN,
    capabilities=(
        Capability(CapabilityType.AGENT, "plan"),
        Capability(CapabilityType.ANSWER, "compose"),
        Capability(CapabilityType.TOOL, ASK_USER),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "max_steps": {"type": "integer", "minimum": 1, "maximum": 20},
            "model_profile_id": {"type": "string"},
        },
    },
    permissions=("model:invoke", "tool:execute"),
    description="The built-in planner/executor loop, including ask_user pauses.",
    lifecycle_scope=LifecycleScope.RUN,
)


def is_plain_greeting(question: str) -> bool:
    """Keep a planner's mistaken ask_user choice from pausing a simple greeting."""
    value = re.sub(r"[\s!！?？.,，。]+", "", (question or "").casefold())
    return value in {
        "hi", "hello", "hey", "hellothere", "goodmorning", "goodafternoon", "goodevening",
        "你好", "您好", "嗨", "哈喽", "早上好", "上午好", "下午好", "晚上好", "在吗",
    }


def _normalized_text(text: str) -> str:
    return re.sub(r"[\s!！?？.,，。:：;；、\"'“”‘’()（）\[\]【】]+", "", (text or "").casefold())


def _mirrors_user_question(user_question: str, ask_question: str) -> bool:
    """Whether ``ask_user`` is just repeating the user's own message.

    A planner that copies the question into ``ask_user`` would park the run in
    waiting_input and, once the user types anything, echo that text back as the
    final answer. Such a step carries no clarifying value, so it is dropped and
    the run answers directly instead.
    """
    user_text = _normalized_text(user_question)
    ask_text = _normalized_text(ask_question)
    if not user_text or not ask_text:
        return False
    return ask_text == user_text or (len(ask_text) >= 6 and ask_text in user_text)


def normalize_plan(plan: Plan, question: str) -> Plan:
    """Drop ``ask_user`` steps this runtime cannot turn into a useful pause.

    After the user answers, the runtime does not replan: an ask_user-only plan
    would park the run in waiting_input and eventually echo the answer as the
    conclusion. Such a plan becomes a direct answer. Inside a mixed plan only
    the questions that merely repeat the user's own message are dropped.
    """
    tool_steps = [step for step in plan.steps if step.tool != ASK_USER]
    if tool_steps:
        plan.steps = [
            step for step in plan.steps
            if step.tool != ASK_USER
            or not _mirrors_user_question(question, str(step.arguments.get("question") or ""))
        ]
    else:
        plan.steps = []
    return plan


@dataclass(frozen=True, slots=True)
class NativeAgent:
    """One native Agent assembly for a run: question, tools, planner, context."""

    question: str
    tools: Sequence[Mapping[str, Any]] = ()
    planner: Planner | None = None
    existing_plan: Plan | None = None
    context: str = ""

    def bindings(self) -> RunBindings:
        """The exact bindings the kernel needs to plan and execute this run."""
        return RunBindings(
            tools=self.tools,
            planner=self.planner,
            plan_factory=build_plan,
            existing_plan=self.existing_plan,
            normalize_plan=lambda plan: normalize_plan(plan, self.question),
            context=self.context,
        )

    def plan(self, request: RunRequest, engine: HarnessEngine) -> PlanResult:
        """Plan through the kernel, reusing the checkpoint when present."""
        return engine.plan(request, self.bindings())


def assemble(
    *,
    question: str,
    tools: Sequence[Mapping[str, Any]] = (),
    planner: Planner | None = None,
    existing_plan: Plan | None = None,
    context: str = "",
) -> NativeAgent:
    return NativeAgent(
        question=question,
        tools=tools,
        planner=planner,
        existing_plan=existing_plan,
        context=context,
    )

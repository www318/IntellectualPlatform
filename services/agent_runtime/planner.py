"""Multi tool planning for Agent runs (WP11.8).

The planner turns a question into a **plan**: which tools to call, with which
arguments, and which step depends on which.

Two planners are supported:

* an injected **LLM planner** receives the question and the function-calling
  schema of the bound tools and returns the steps explicitly, including the
  dependencies and the ``{{step.field}}`` argument references
* the **deterministic planner** is the fallback when no model is configured.
  It picks the tools whose description matches the question and derives the
  dependencies from what the tools need: a tool whose required arguments
  cannot be derived from the question alone must consume the output of an
  earlier step.

Whatever the planner proposes is re-validated against the registered tool
schema before it becomes a ``Plan``: an argument the schema rejects is dropped,
and a plan that still could not run is replaced by the deterministic one. That
is what keeps a hallucinated argument from reaching a remote tool.

The deterministic planner is not a toy: it is what makes the orchestration
verifiable without a model, and its decisions are explainable.
"""
from __future__ import annotations

from typing import Any, Callable

from services.agent_runtime.orchestrator import Plan, PlanStep, is_placeholder
from services.agent_runtime.remote_mcp import validate_arguments
from services.agent_runtime.tool_selector import (
    build_arguments,
    build_function_schema,
    can_derive_arguments,
    extract_command,
    score_tool,
)

#: An LLM planner returns the steps of a plan.
Planner = Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]]

#: How many tools a single plan may call.
MAX_PLAN_STEPS = 6


def _schema_of(tool: dict[str, Any]) -> dict[str, Any]:
    return tool.get("input_schema") or tool.get("inputSchema") or {}


def _required_of(tool: dict[str, Any]) -> list[str]:
    return list(_schema_of(tool).get("required") or [])


def sanitize_arguments(tool: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    """Drop the arguments the schema rejects, one value at a time.

    Each value is checked on its own, so an illegal ``level`` no longer throws
    away the ``customer_id`` that came with it. ``{{step.field}}`` references
    are kept untouched: they are resolved when the step runs.
    """
    schema = _schema_of(tool)
    properties = schema.get("properties") or {}
    declared_only = schema.get("additionalProperties") is False
    clean: dict[str, Any] = {}
    for name, value in arguments.items():
        if name.startswith("__"):
            continue
        spec = properties.get(name)
        if not isinstance(spec, dict):
            if not declared_only:
                clean[name] = value
            continue
        if is_placeholder(value):
            clean[name] = value
            continue
        try:
            validate_arguments({"type": "object", "properties": {name: spec}, "required": [name]}, {name: value})
        except ValueError:
            continue
        clean[name] = value
    return clean


def _can_execute(tool: dict[str, Any], arguments: dict[str, Any], depends_on: list[str]) -> bool:
    """Whether a step can still be executed after sanitising.

    A missing required argument is only acceptable when the step declares a
    dependency: the orchestrator fills it from that step's output. An
    unresolved ``{{step.field}}`` reference is only a value when the step
    really depends on that step.
    """
    for name in _required_of(tool):
        if name not in arguments:
            return bool(depends_on)
        if is_placeholder(arguments[name]) and not depends_on:
            return False
    return True


def _build_steps(
    raw: list[dict[str, Any]],
    by_name: dict[str, Any],
    strict: bool,
) -> list[PlanStep]:
    steps: list[PlanStep] = []
    for index, item in enumerate(raw[:MAX_PLAN_STEPS]):
        name = item.get("tool") or item.get("name")
        tool = by_name.get(name)
        if tool is None:
            continue
        arguments = sanitize_arguments(tool, dict(item.get("arguments") or {}))
        depends_on = [str(dependency) for dependency in item.get("depends_on") or []]
        if strict and not _can_execute(tool, arguments, depends_on):
            # One unusable step makes the whole plan unusable: the caller falls
            # back to the deterministic plan instead of running a broken step.
            return []
        # The schema travels with the step so the orchestrator knows which
        # arguments are required and can fill them from an earlier step.
        arguments["__schema__"] = _schema_of(tool)
        steps.append(
            PlanStep(
                step_id=item.get("step_id") or f"step{index + 1}",
                tool=name,
                arguments=arguments,
                depends_on=depends_on,
                description=item.get("description") or tool.get("description", ""),
                timeout_seconds=float(item.get("timeout_seconds") or 30.0),
                max_attempts=int(item.get("max_attempts") or 3),
            )
        )
    return steps


def _accepts_question(tool: dict[str, Any]) -> bool:
    """Whether a tool answers a bare question (it declares a question/query input).

    Used only for the "nothing matched" fallback: a tool whose inputs are
    identifiers or numbers cannot be driven by an arbitrary question, so it must
    not become the default just because its name sorts first.
    """
    schema = _schema_of(tool)
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    if not all((properties.get(name) or {}).get("type") == "string" for name in required):
        return False
    return any(name in {"question", "query"} for name in properties)


def _match_threshold(tool: dict[str, Any]) -> int:
    """How many shared tokens a tool needs to be selected by wording alone.

    CJK is tokenised per character, so a single shared character ("差" in
    "差旅报销" and "修订差异") is not evidence. A tool that declares required
    inputs is normally asked for by name; one that takes nothing must match on at
    least two tokens, otherwise it would hijack unrelated questions.
    """
    return 1 if _required_of(tool) else 2


def _is_ask_user(tool: dict[str, Any]) -> bool:
    """Whether the tool pauses the run to ask the user a question.

    Asking is a deliberate LLM decision, never a lexical fallback: otherwise a
    question with no keyword match would be answered with another question.
    """
    return str(tool.get("name") or "") == "ask_user"


def deterministic_plan(question: str, tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Select the tools and derive their dependencies without a model."""
    usable = [tool for tool in tools if tool.get("enabled", True)]
    if not usable:
        return []

    scored = sorted(
        ((score_tool(question, tool), index, tool) for index, tool in enumerate(usable)),
        key=lambda item: (-item[0], item[1]),
    )
    # ask_user 只作为最后手段（例如该 Agent 只绑定了提问工具），
    # 不参与关键词匹配，也不抢占普通问答的兜底。
    non_ask = [item for item in scored if not _is_ask_user(item[2])]
    matched = [item for item in non_ask if item[0] >= _match_threshold(item[2])]
    if not matched:
        # Nothing matched lexically: prefer a tool that can actually answer a
        # question. Falling back to the first row would hand every unclassified
        # question to whichever tool happens to sort first.
        preferred = [item for item in non_ask if _accepts_question(item[2])]
        matched = (preferred or [item for item in non_ask if can_derive_arguments(item[2], question)]
                   or non_ask[:1])[:1]

    selected = [item[2] for item in matched[:MAX_PLAN_STEPS]]
    # A tool whose required arguments the question can supply runs first: the
    # tools that need a value only another tool can produce consume that output.
    # A tool that declares no required argument needs no producer, so it must not
    # be hoisted here: otherwise a zero-argument tool could hijack every plan.
    derivable = [
        item[2] for item in scored
        if not _is_ask_user(item[2]) and _required_of(item[2]) and can_derive_arguments(item[2], question)
    ]
    needs_producer = any(
        _required_of(tool) and not can_derive_arguments(tool, question) for tool in selected
    )
    if needs_producer and derivable and not any(tool in derivable for tool in selected):
        producer = derivable[0]
        if producer not in selected:
            selected = [producer] + selected[: max(0, MAX_PLAN_STEPS - 1)]
    ordered = sorted(selected, key=lambda tool: 0 if can_derive_arguments(tool, question) else 1)

    steps: list[dict[str, Any]] = []
    previous_step_id = ""
    for index, tool in enumerate(ordered):
        # The deterministic path can only fill arguments it can derive from the
        # question, unless an earlier step produces the missing value. Tools such
        # as workspace_write need path/content from a model and are never safely
        # guessed here.
        if not can_derive_arguments(tool, question):
            if tool.get("name") == "workspace_write" or not previous_step_id:
                continue
        step_id = f"step{index + 1}"
        arguments = build_arguments(tool, question)
        depends_on: list[str] = []
        # A tool that cannot be satisfied from the question alone must consume
        # the output of an earlier step.
        if previous_step_id and not can_derive_arguments(tool, question):
            depends_on = [previous_step_id]
        steps.append(
            {
                "step_id": step_id,
                "tool": tool["name"],
                "arguments": arguments,
                "depends_on": depends_on,
                "description": tool.get("description", ""),
            }
        )
        previous_step_id = step_id
    return steps


def build_plan(question: str, tools: list[dict[str, Any]], planner: Planner | None = None) -> Plan:
    """Build the plan for a question.

    @param question the user question
    @param tools the tools bound to the Agent
    @param planner optional LLM planner; its steps win when they are executable
    """
    # 命令必须由用户在当前问题里显式给出。只提到“命令结果”之类上下文时，
    # 不把命令工具交给模型，避免模型自行补一条命令去执行。
    if not extract_command(question):
        tools = [tool for tool in tools if tool.get("name") != "local_run_command"]
    raw: list[dict[str, Any]] = []
    if planner is not None:
        try:
            raw = planner(question, build_function_schema(tools)) or []
        except Exception:
            raw = []

    by_name = {tool.get("name"): tool for tool in tools}
    steps = _build_steps(raw, by_name, strict=True) if raw else []
    if not steps:
        steps = _build_steps(deterministic_plan(question, tools), by_name, strict=False)
    return Plan(steps=steps, question=question)

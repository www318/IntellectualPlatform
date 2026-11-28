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

The deterministic planner is not a toy: it is what makes the orchestration
verifiable without a model, and its decisions are explainable.
"""
from __future__ import annotations

from typing import Any, Callable

from services.agent_runtime.orchestrator import Plan, PlanStep
from services.agent_runtime.tool_selector import (
    build_arguments,
    build_function_schema,
    can_derive_arguments,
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


def deterministic_plan(question: str, tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Select the tools and derive their dependencies without a model."""
    usable = [tool for tool in tools if tool.get("enabled", True)]
    if not usable:
        return []

    scored = sorted(
        ((score_tool(question, tool), index, tool) for index, tool in enumerate(usable)),
        key=lambda item: (-item[0], item[1]),
    )
    matched = [item for item in scored if item[0] > 0]
    if not matched:
        # Nothing matched lexically: run the first tool, it is the only one the
        # Agent can be expected to handle.
        matched = [scored[0]]

    selected = [item[2] for item in matched[:MAX_PLAN_STEPS]]

    steps: list[dict[str, Any]] = []
    previous_step_id = ""
    for index, tool in enumerate(selected):
        step_id = f"step{index + 1}"
        arguments = build_arguments(tool, question)
        depends_on: list[str] = []
        # A tool that cannot be satisfied from the question alone must consume
        # the output of an earlier step.
        if index > 0 and not can_derive_arguments(tool, question):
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
    @param planner optional LLM planner; its steps win when it returns usable ones
    """
    raw: list[dict[str, Any]] = []
    if planner is not None:
        try:
            raw = planner(question, build_function_schema(tools)) or []
        except Exception:
            raw = []
    if not raw:
        raw = deterministic_plan(question, tools)

    by_name = {tool.get("name"): tool for tool in tools}
    steps: list[PlanStep] = []
    for index, item in enumerate(raw[:MAX_PLAN_STEPS]):
        name = item.get("tool") or item.get("name")
        tool = by_name.get(name)
        if tool is None:
            continue
        arguments = dict(item.get("arguments") or {})
        # The schema travels with the step so the orchestrator knows which
        # arguments are required and can fill them from an earlier step.
        arguments["__schema__"] = _schema_of(tool)
        steps.append(
            PlanStep(
                step_id=item.get("step_id") or f"step{index + 1}",
                tool=name,
                arguments=arguments,
                depends_on=list(item.get("depends_on") or []),
                description=item.get("description") or tool.get("description", ""),
                timeout_seconds=float(item.get("timeout_seconds") or 30.0),
                max_attempts=int(item.get("max_attempts") or 3),
            )
        )
    return Plan(steps=steps, question=question)

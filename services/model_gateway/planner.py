"""LLM planner for Agent runs.

``services/agent_runtime/planner.py`` already accepts an injected planner and
falls back to a deterministic one. This module supplies the real thing: a
prompt that receives the function-calling schema of the tools bound to the
Agent and returns an explicit plan, including ``{{step.field}}`` argument
references between steps.

Two properties matter more than "being smart":

* **the plan is data, not code** — every step is re-validated against the
  registered tool schema before execution, so a hallucinated tool or argument
  is dropped instead of executed;
* **it always degrades** — a malformed answer, a timeout or an unconfigured
  model returns ``None`` and the deterministic planner takes over.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Callable

from services.model_gateway.budget import check_budget
from services.model_gateway.call_control import ModelCallDenied, call_purpose
from services.model_gateway.client import ChatClient, get_chat_client
from services.model_gateway.usage import record_usage

logger = logging.getLogger("ipx.model_gateway.planner")

DEFAULT_PLANNER_MAX_TOKENS = 700
PLANNER_MAX_TOKENS_LIMIT = 4096


def planner_max_tokens() -> int:
    """Output budget for one planner response.

    A coding plan can legitimately carry a complete file body (for example a
    local_write_file ``content`` argument). Capping every plan at 700 tokens
    truncates that JSON mid-string, turning a valid plan into an invalid one
    and sending the run to the deterministic fallback instead of the write.
    Deployments may raise the cap, bounded so one planning call cannot become
    an unbounded model request.
    """
    raw = os.getenv("IPX_PLANNER_MAX_TOKENS", str(DEFAULT_PLANNER_MAX_TOKENS)).strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_PLANNER_MAX_TOKENS
    return max(256, min(value, PLANNER_MAX_TOKENS_LIMIT))


class PlannerSteps(list[dict[str, Any]]):
    """List-compatible planner output carrying the decision behind the list.

    An empty list is a valid model decision when the user needs no tool. The
    metadata lets the runtime distinguish it from empty output caused by a
    planner failure without changing the injected Planner callback contract.
    """

    def __init__(self, steps=(), *, mode: str = "rules", reason: str = ""):
        super().__init__(steps)
        self.mode = mode
        self.reason = reason

SYSTEM_PROMPT = (
    "你是企业智能体的任务规划器。根据用户问题和可用工具，输出一个 JSON 计划。\n"
    "规则：\n"
    "1. 只使用给定工具清单里的工具名，不要发明工具。\n"
    "2. 每个步骤的参数必须符合该工具的 JSON Schema；无法从问题中直接得到、"
    "但可由前面步骤结果提供的参数，写成 {{step1.data.field}} 这样的引用。\n"
    "3. 必需参数不能留空，也不能填猜测值：读取具体文件前先规划 local_search_files 或 "
    "local_list_dir，再用 {{step1.results.0.path}} 这类引用取真实路径。"
    "local_search_files 的 query 只填文件名或关键片段（如 desktop、package.json、tsconfig.json），"
    "不要把整句问题填进去，也不要编造不存在的路径。\n"
    "4. 有依赖的步骤放进 depends_on；没有依赖就不要声明。\n"
    "5. 步骤数不超过 {max_steps}，能在一步完成就不要拆成多步。\n"
    "6. 只有用户请求确实缺少执行所必需的信息、且无法从上下文推导时，才调用 ask_user；"
    "不要为了普通问答、问候、询问模型身份或工具无法回答的问题而追问。\n"
    "7. 如果请求是直接问答且不需要任何工具，返回空 steps。\n"
    "8. 用户要求查找、列出或读取本机/当前工作区文件时，只能使用 local_search_files（按文件名递归搜索）、local_list_dir 或 local_read_file；"
    "不得改用 web_search、web_research 或 web_fetch。若本地工具不在清单中，返回空 steps。\n"
    "9. 修改已有文件内容时优先使用 local_apply_patch（按 old→new 精确替换）；local_write_file 仅用于新建文件或整文件重写。\n"
    "10. 用户明确要求在本机项目创建或修改代码时，必须规划本地写入工具实际落盘；创建文件用 local_write_file，修改前先读文件并用 local_apply_patch。不能只输出代码块代替写入。\n"
    "11. 如果上下文给出了本工作区的验证命令，编码任务完成后应运行至少一条并在最终答复中报告结果。\n"
    "12. 当清单里有 delegate_to_agent 时，只有在子任务确实需要另一种角色或另一组工具、"
    "且能写成自包含指令时才委派；不要把整个用户请求原样转发。task 字段必须写清目标、可用输入、"
    "预期输出格式、禁止操作和完成标准；constraints 列出硬限制。"
    "target_agent_id 只能取自给定的可委派 Agent 清单，不要编造 id。"
    "多个互相独立的子任务可以放进不同步骤并行委派，用 depends_on 表达先后。\n"
    "13. 只输出 JSON，不要解释，不要 Markdown 代码块。\n"
    '输出格式：{{"steps":[{{"step_id":"step1","tool":"工具名","arguments":{{}},"depends_on":[],"description":"意图"}}]}}'
)


def planner_mode() -> str:
    return os.getenv("IPX_PLANNER_MODE", "auto").strip().lower() or "auto"


def _strip_json(text: str) -> Any:
    """Models wrap JSON in prose or fences; recover the first object."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            return None
    return None


def _tool_names(schemas: list[dict[str, Any]]) -> set[str]:
    names = set()
    for schema in schemas:
        function = schema.get("function") if isinstance(schema, dict) else None
        name = (function or {}).get("name") or (schema or {}).get("name")
        if name:
            names.add(str(name))
    return names


def normalize_steps(payload: Any, schemas: list[dict[str, Any]], max_steps: int) -> list[dict[str, Any]]:
    """Keep only steps that reference a registered tool."""
    if isinstance(payload, dict):
        raw_steps = payload.get("steps") or payload.get("plan") or []
    elif isinstance(payload, list):
        raw_steps = payload
    else:
        raw_steps = []
    if not isinstance(raw_steps, list):
        return []
    known = _tool_names(schemas)
    steps: list[dict[str, Any]] = []
    for item in raw_steps:
        if not isinstance(item, dict):
            continue
        name = str(item.get("tool") or item.get("name") or "")
        if name not in known:
            continue
        arguments = item.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}
        depends_on = item.get("depends_on") or item.get("dependsOn") or []
        steps.append(
            {
                "step_id": str(item.get("step_id") or item.get("stepId") or f"step{len(steps) + 1}"),
                "tool": name,
                "arguments": arguments,
                "depends_on": [str(dependency) for dependency in depends_on if isinstance(dependency, (str, int))],
                "description": str(item.get("description") or "")[:500],
            }
        )
        if len(steps) >= max_steps:
            break
    return steps


def make_llm_planner(
    db,
    tenant_id: str,
    *,
    client: ChatClient | None = None,
    max_steps: int = 6,
    run_id: str | None = None,
    on_reasoning: Callable[[str], None] | None = None,
    system_prompt: str = "",
    on_diagnostic: Callable[[dict[str, Any]], None] | None = None,
) -> Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Build the planner callback injected into ``build_plan``.

    ``on_reasoning`` receives the planner model's own thinking text (when the
    provider returns one) so the UI can show why a plan was chosen.
    The returned callable never raises. Failure metadata tells the caller to
    use deterministic planning; a valid empty model plan means direct answer.
    """

    def report(payload: dict[str, Any]) -> None:
        """Diagnostics are best-effort: never break planning because of logging."""
        if on_diagnostic is None:
            return
        try:
            on_diagnostic(payload)
        except Exception:
            logger.warning("planner diagnostic callback failed", exc_info=True)

    def planner(question: str, schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
        chat = client or get_chat_client()
        if chat is None:
            report({"mode": "rules", "reason": "no_model", "model": ""})
            return PlannerSteps(mode="rules", reason="no_model")
        # Checked before the planning call: callers swallow planner failures
        # and fall back to the deterministic plan, but an exhausted budget must
        # not silently keep spending on the planner.
        check_budget(db, tenant_id, run_id=run_id)
        catalog = []
        for schema in schemas:
            function = (schema or {}).get("function") or {}
            catalog.append(
                {
                    "name": function.get("name"),
                    "description": function.get("description", ""),
                    "parameters": function.get("parameters") or {},
                }
            )
        system_content = SYSTEM_PROMPT.format(max_steps=max_steps)
        if system_prompt.strip():
            # The Agent's own role prompt sits *under* the platform contract:
            # it can narrow behaviour, never widen tools or permissions.
            system_content += "\n\n【Agent 角色】\n" + system_prompt.strip()[:4000]
        messages = [
            {"role": "system", "content": system_content},
            {
                "role": "user",
                "content": "可用工具：\n" + json.dumps(catalog, ensure_ascii=False)
                + "\n\n用户问题：\n" + question,
            },
        ]
        started = time.monotonic()
        try:
            from services.observability import span

            with span("ipx.llm.planner", {"ipx.tenant_id": tenant_id, "ipx.model": getattr(chat, "model", "")}) as current:
                with call_purpose("planner"):
                    result = chat.complete(
                        messages, temperature=0.0, max_tokens=planner_max_tokens(),
                    )
                if current is not None:
                    current.set_attribute("ipx.prompt_tokens", result.prompt_tokens)
                    current.set_attribute("ipx.completion_tokens", result.completion_tokens)
        except ModelCallDenied:
            # A denied authorization is not a reason to "degrade" into a rules
            # plan: stop the run instead of quietly working around the cap.
            raise
        except Exception as error:
            record_usage(
                db, tenant_id, "planner", model=getattr(chat, "model", ""),
                latency_ms=int((time.monotonic() - started) * 1000), status="error",
                run_id=run_id,
            )
            logger.warning("LLM planner failed; using deterministic plan: %s", error)
            report({
                "mode": "rules", "reason": "model_error",
                "error": type(error).__name__,
                "model": str(getattr(chat, "model", "") or ""),
            })
            return PlannerSteps(mode="rules", reason="model_error")
        payload = _strip_json(result.text)
        steps = normalize_steps(payload, schemas, max_steps)
        if on_reasoning is not None and (result.reasoning or "").strip():
            on_reasoning(result.reasoning.strip())
        valid_empty_plan = (
            isinstance(payload, dict)
            and isinstance(payload.get("steps"), list)
            and not payload["steps"]
        )
        if not steps and not valid_empty_plan:
            reason = "invalid_plan"
            mode = "rules"
        elif not steps:
            reason = "no_steps"
            mode = "model"
        else:
            reason = "planned"
            mode = "model"
        record_usage(
            db, tenant_id, "planner", model=result.model,
            prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens,
            cached_input_tokens=result.cached_input_tokens, reasoning_tokens=result.reasoning_tokens,
            latency_ms=result.latency_ms,
            status="ok" if steps or valid_empty_plan else "fallback",
            run_id=run_id,
        )
        if reason == "invalid_plan":
            logger.info("LLM planner returned no usable step; using deterministic plan")
        report({
            "mode": mode,
            "reason": reason,
            "model": str(result.model or ""),
            "planned_steps": len(steps),
        })
        return PlannerSteps(steps, mode=mode, reason=reason)

    return planner


def planner_for(
    db,
    tenant_id: str,
    tools: list[dict[str, Any]],
    max_steps: int = 6,
    run_id: str | None = None,
    client: ChatClient | None = None,
    on_reasoning: Callable[[str], None] | None = None,
    system_prompt: str = "",
    on_diagnostic: Callable[[dict[str, Any]], None] | None = None,
):
    """Planner to hand to ``build_plan``, or ``None`` for deterministic mode.

    ``client`` is the chat client of the Model Profile this run uses; without
    one the platform default model is used.
    """
    mode = planner_mode()
    if mode == "deterministic":
        if on_diagnostic is not None:
            on_diagnostic({"mode": "rules", "reason": "planner_disabled", "model": ""})
        return None
    chat = client or get_chat_client()
    if mode == "llm" and chat is None:
        logger.warning("IPX_PLANNER_MODE=llm but no chat model is configured; using deterministic plan")
        if on_diagnostic is not None:
            on_diagnostic({"mode": "rules", "reason": "no_model", "model": ""})
        return None
    if chat is None:
        if on_diagnostic is not None:
            on_diagnostic({"mode": "rules", "reason": "no_model", "model": ""})
        return None
    return make_llm_planner(
        db, tenant_id, client=chat, max_steps=max_steps, run_id=run_id,
        on_reasoning=on_reasoning, system_prompt=system_prompt,
        on_diagnostic=on_diagnostic,
    )

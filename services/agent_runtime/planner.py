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

import re
from typing import Any, Callable

from services.agent_runtime.orchestrator import Plan, PlanStep, is_placeholder
from services.model_gateway.call_control import ModelCallDenied
from services.agent_runtime.remote_mcp import validate_arguments
from services.agent_runtime.tool_selector import (
    build_arguments,
    is_usable_query,
    normalize_query,
    search_query,
    build_function_schema,
    can_derive_arguments,
    extract_command,
    render_tool_catalog,
    score_tool,
    split_tool_pool,
)

#: An LLM planner returns the steps of a plan.
Planner = Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]]

#: How many tools a single plan may call.
MAX_PLAN_STEPS = 6

#: 路由规则只做"偏见"提示，不替换模型判断：命中文件信号时明确告诉规划器
#: 优先本地工具，避免把「找出工作区里的 notes.txt」规划成网页检索。
FILE_ROUTE_KEYWORDS = (
    "工作区", "文件", "目录", "文件夹", "读取", "读一下", "写入", "写文件", "修改文件",
    "项目里", "仓库里", "本机", "本地文件", "代码文件",
)
WEB_ROUTE_KEYWORDS = (
    "网上", "联网", "上网", "搜索一下", "搜一下", "最新", "新闻", "外部资料", "web", "internet",
)
SEARCH_ROUTE_KEYWORDS = (
    "找出", "查找", "找一下", "搜索", "搜一下", "查一下", "定位", "find", "search", "locate",
)
FILE_EXTENSIONS = (
    ".txt", ".md", ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yaml", ".yml",
    ".toml", ".css", ".html", ".rs", ".go", ".java", ".sql", ".sh",
)


def _tool_name(tool: dict[str, Any]) -> str:
    function = tool.get("function") if isinstance(tool, dict) else None
    return str((function or {}).get("name") or (tool or {}).get("name") or "")


def _file_signals(question: str) -> list[str]:
    """文件名与路径比泛化的「文件」更可靠，优先级也更高。"""
    signals = [word for word in FILE_ROUTE_KEYWORDS if word in question]
    for token in re.split(r"\s+", question):
        clean = token.strip("，。,.!?;:'\"()（）[]【】<>《》")
        lowered = clean.lower()
        if not clean:
            continue
        if "/" in clean or "\\" in clean or lowered.endswith(FILE_EXTENSIONS):
            if clean not in signals:
                signals.append(clean)
    return signals


def _search_query(question: str, file_signals: list[str]) -> str:
    """预填搜索只用用户明确写出的文件名/路径，不做关键词猜测。"""
    for signal in reversed(file_signals):
        if signal in FILE_ROUTE_KEYWORDS:
            continue
        return signal
    return ""


_SMALL_TALK = re.compile(
    r"^(?:(?:hi|hello|hey|yo|thanks|thank\s+you|ok(?:ay)?|good\s+(?:morning|afternoon|evening))"
    r"|(?:你好|您好|哈喽|嗨|在吗|早上好|下午好|晚上好|谢谢|多谢|收到|好的|嗯))"
    r"[\s!！。,.，?？~～]*$",
    re.IGNORECASE,
)


def is_small_talk(question: str) -> bool:
    """True for a pure greeting/acknowledgement that must not call any tool."""
    text = (question or "").strip()
    return bool(text) and len(text) <= 24 and bool(_SMALL_TALK.match(text))


_SELF_INQUIRY = re.compile(
    r"^(?:"
    r"(?:请问)?(?:你|您)(?:是|叫)(?:谁|什么|干什么的|做什么的)"
    r"|(?:请)?(?:介绍|说说|讲讲|聊聊)(?:一下|下)?(?:你|您)(?:自己|的能力|的功能)?"
    r"|(?:你|您)(?:都|到底|究竟)?(?:能|会|可以|支持|有)"
    r"(?:干|做|帮(?:我|用户)?(?:做)?|提供)?"
    r"(?:些什么|什么|哪些|些|啥)(?:事情|功能|能力|工具|本领)?"
    r"|(?:你|您)的(?:能力|功能|用途|定位)(?:是什么|有哪些)?"
    r"|what\s+can\s+you\s+do|who\s+are\s+you|what\s+are\s+you"
    r"|your\s+capabilities|what\s+do\s+you\s+support"
    r")[\s!！。,.，?？~～]*$",
    re.IGNORECASE,
)


def is_self_inquiry(question: str) -> bool:
    """True when the user asks about the assistant itself, not about the world.

    这类问题应该由角色提示词和已绑定工具直接回答，检索网页只会得到无关资料。
    """
    text = (question or "").strip()
    return bool(text) and len(text) <= 40 and bool(_SELF_INQUIRY.match(text))


def infer_tool_bias(question: str, available_tools: list[dict[str, Any]]) -> dict[str, Any]:
    """规则层路由：返回 ``{bias, keywords, prefilled_step}``。

    ``bias`` 只影响规划 prompt 的提示语与（可选的）第一步预填；模型仍然可以
    改路线。文件信号优先于网络信号：同时出现「notes.txt」和「最新」时，
    以文件名代表的本地意图为准。
    """
    names = {_tool_name(tool) for tool in available_tools if isinstance(tool, dict)}
    file_signals = _file_signals(question)
    web_signals = [word for word in WEB_ROUTE_KEYWORDS if word.lower() in question.lower()]
    if file_signals:
        bias, keywords = "local_file", file_signals
    elif web_signals:
        bias, keywords = "web", web_signals
    else:
        bias, keywords = None, []

    prefilled: dict[str, Any] | None = None
    wants_search = any(word.lower() in question.lower() for word in SEARCH_ROUTE_KEYWORDS)
    if bias == "local_file" and wants_search:
        query = _search_query(question, file_signals)
        if query and "local_search_files" in names:
            prefilled = {"tool": "local_search_files", "arguments": {"query": query}}
        elif query and "local_read_file" in names:
            prefilled = {"tool": "local_read_file", "arguments": {"path": query}}
    return {"bias": bias, "keywords": keywords, "prefilled_step": prefilled}


def route_instruction(hint: dict[str, Any]) -> str:
    if hint.get("bias") == "local_file":
        return (
            "路由提示：本次请求指向本机工作区文件。优先使用 local_* 工具；"
            "web_research/web_search 仅在用户明确要求外部信息时使用。"
        )
    if hint.get("bias") == "web":
        return "路由提示：本次请求需要外部信息。外部信息优先使用 web_research/web_search。"
    return ""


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
    required = set(_required_of(tool))
    declared_only = schema.get("additionalProperties") is False
    clean: dict[str, Any] = {}
    for name, value in arguments.items():
        if name.startswith("__"):
            continue
        # 空的必需参数不是"参数值"：模型给出 path="" 时，交给依赖交接或判定
        # 该步骤不可执行，而不是把一个空路径真的发下去。
        if name in required and isinstance(value, str) and not value.strip():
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
    if not _has_concrete_write_arguments(tool, arguments):
        return False
    for name in _required_of(tool):
        value = arguments.get(name, "")
        if name not in arguments or (isinstance(value, str) and not value.strip()):
            return bool(depends_on)
        if is_placeholder(value) and not depends_on:
            return False
    return True


def _has_concrete_write_arguments(tool: dict[str, Any], arguments: dict[str, Any]) -> bool:
    """Whether a write step carries the change itself, not just a target path.

    ``content`` and ``edits`` cannot be filled from an earlier read result by
    field name. Letting them through on the strength of a dependency produces
    an approval whose execution can only fail (``edits is required``) or,
    worse, a write that copies the old ``content`` back unchanged. Drop the
    step; the loop can plan again with the observations from completed reads.

    This applies to deterministic fallback steps too (``strict=False``):
    generated arguments are not automatically executable arguments.
    """
    concrete: dict[str, tuple[str, ...]] = {
        "local_write_file": ("content",),
        "local_apply_patch": ("edits",),
    }

    def unresolved_placeholder(value: Any) -> bool:
        if isinstance(value, str):
            text = value.strip()
            return is_placeholder(text) or (
                text.startswith("{") and text.endswith("}") and "step" in text.lower()
            )
        if isinstance(value, dict):
            return any(unresolved_placeholder(item) for item in value.values())
        if isinstance(value, list):
            return any(unresolved_placeholder(item) for item in value)
        return False

    for name in concrete.get(_tool_name(tool), ()):
        value = arguments.get(name)
        if value is None or (isinstance(value, str) and not value.strip()):
            return False
        if unresolved_placeholder(value):
            return False
        if isinstance(value, (list, dict)) and (not value or unresolved_placeholder(value)):
            return False
    return True


def _build_steps(
    raw: list[dict[str, Any]],
    by_name: dict[str, Any],
    strict: bool,
) -> list[PlanStep]:
    steps: list[PlanStep] = []
    prepared: list[tuple[str, str, dict[str, Any], list[str], dict[str, Any]]] = []
    dropped: set[str] = set()
    for index, item in enumerate(raw[:MAX_PLAN_STEPS]):
        name = item.get("tool") or item.get("name")
        step_id = str(item.get("step_id") or f"step{index + 1}")
        tool = by_name.get(name)
        depends_on = [str(dependency) for dependency in item.get("depends_on") or []]
        if tool is None:
            dropped.add(step_id)
            continue
        raw_arguments = dict(item.get("arguments") or {})
        # 显式给成空串的必需参数永远是坏步骤：它不会由插件补齐，工具只会报错。
        blanks_required = [
            name for name in _required_of(tool)
            if name in raw_arguments
            and isinstance(raw_arguments[name], str)
            and not raw_arguments[name].strip()
        ]
        if blanks_required and not depends_on:
            dropped.add(step_id)
            continue
        arguments = sanitize_arguments(tool, raw_arguments)
        if not _has_concrete_write_arguments(tool, arguments):
            dropped.add(step_id)
            continue
        if strict and not _can_execute(tool, arguments, depends_on):
            dropped.add(step_id)
            continue
        prepared.append((step_id, str(name), arguments, depends_on, item))

    # 依赖被丢弃的步骤同样跑不了：迭代传播，直到不再变化，避免留下半截计划。
    # 这也适用于确定性回退计划：它们不经过 strict 校验，但仍不能带着悬空依赖执行。
    changed = True
    while changed:
        changed = False
        for step_id, _name, _arguments, depends_on, _item in prepared:
            if step_id in dropped:
                continue
            if any(dependency in dropped for dependency in depends_on):
                dropped.add(step_id)
                changed = True

    for step_id, name, arguments, depends_on, item in prepared:
        if step_id in dropped:
            continue
        # The schema travels with the step so the orchestrator knows which
        # arguments are required and can fill them from an earlier step.
        arguments["__schema__"] = _schema_of(by_name[name])
        steps.append(
            PlanStep(
                step_id=step_id,
                tool=name,
                arguments=arguments,
                depends_on=depends_on,
                description=item.get("description") or by_name[name].get("description", ""),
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


def _expand_deferred_steps(
    planner: Planner,
    question: str,
    raw: list[dict[str, Any]],
    deferred: list[dict[str, Any]],
    by_name: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """第二轮：只为目录里被选中的工具补发完整 schema，让模型补全参数。

    第一轮模型看得到名字却看不到参数定义，直接采用它的参数会在服务端 schema
    校验失败。这里把选中的少数工具再发一次，并且只接受落在选中集合里的步骤，
    防止第二轮擅自扩大计划范围。
    """
    names = {str(tool.get("name") or "") for tool in deferred}
    wanted = [
        name for name in dict.fromkeys(str(step.get("tool") or "") for step in raw)
        if name in names and name in by_name
    ]
    if not wanted:
        return raw, {"expanded": []}
    instruction = "为下列工具补全参数，只输出用到这些工具的步骤：" + "、".join(wanted)
    try:
        detailed = planner(f"{question}\n\n{instruction}", build_function_schema(
            [by_name[name] for name in wanted]
        )) or []
    except Exception:
        return raw, {"expanded": wanted, "expansion": "planner_failed"}
    replacements: dict[str, dict[str, Any]] = {}
    extras: list[dict[str, Any]] = []
    for step in detailed:
        if not isinstance(step, dict):
            continue
        tool = str(step.get("tool") or "")
        if tool in wanted and tool not in replacements:
            replacements[tool] = step
        elif tool in wanted:
            extras.append(step)
    if not replacements:
        return raw, {"expanded": wanted, "expansion": "no_steps"}
    merged: list[dict[str, Any]] = []
    for step in raw:
        tool = str(step.get("tool") or "")
        replacement = replacements.pop(tool, None) if tool in wanted else None
        if replacement is None:
            merged.append(step)
            continue
        merged.append({**replacement, "step_id": step.get("step_id") or replacement.get("step_id")})
    merged.extend(extras)
    return merged, {"expanded": wanted, "expansion": "ok"}


def build_plan(
    question: str,
    tools: list[dict[str, Any]],
    planner: Planner | None = None,
    *,
    deterministic_fallback: bool = True,
    route_hint: dict[str, Any] | None = None,
) -> Plan:
    """Build the plan for a question.

    @param question the user question
    @param tools the tools bound to the Agent
    @param planner optional LLM planner; its steps win when they are executable
    """
    # 问候/寒暄没有任何工具意图。交给确定性兜底时，它会被当成“可直接回答的
    # 问题”塞给第一个接受自由文本的工具（通常是 web_search），最后只剩
    # “没有检索到资料”。这类消息直接零步骤，走直答。
    if is_small_talk(question) or is_self_inquiry(question):
        return Plan(steps=[], question=question)
    # 命令必须由用户在当前问题里显式给出。只提到“命令结果”之类上下文时，
    # 不把命令工具交给模型，避免模型自行补一条命令去执行。
    command = extract_command(question)
    if not command:
        tools = [tool for tool in tools if tool.get("name") != "local_run_command"]
    by_name = {tool.get("name"): tool for tool in tools}
    if command and "local_run_command" in (question or "").lower() \
            and "local_run_command" in by_name:
        # 用户点名工具并给出了命令：这就是一步执行，不需要模型再补充网页检索、
        # 读文件之类的步骤——那些步骤既不是用户要的，还会把真正的结果挤成失败项。
        forced = _build_steps(
            [{"tool": "local_run_command", "arguments": {"command": command}}],
            by_name,
            strict=True,
        )
        if forced:
            return Plan(steps=forced, question=question)
    raw: list[dict[str, Any]] = []
    tool_search: dict[str, Any] = {}
    model_chose_no_tools = False
    hint = route_hint if isinstance(route_hint, dict) else infer_tool_bias(question, tools)
    if planner is not None:
        try:
            instruction = route_instruction(hint)
            planned_question = f"{question}\n\n{instruction}" if instruction else question
            # 工具池过大时第一轮只下发常驻工具的完整 schema，其余给目录：
            # 目录足够让模型想到"还有哪个工具"，又不会把参数定义全塞进提示词。
            core, deferred, tool_search = split_tool_pool(tools, question)
            if deferred:
                planned_question = f"{planned_question}\n\n{render_tool_catalog(deferred)}"
            planned = planner(planned_question, build_function_schema(core))
            raw = planned if planned is not None else []
            # A valid LLM no-tool decision is terminal: do not turn it into a
            # rule-selected tool call. Failures still use the deterministic
            # fallback so an unavailable planner does not break tool requests.
            model_chose_no_tools = (
                not raw
                and getattr(planned, "mode", None) == "model"
                and getattr(planned, "reason", None) == "no_steps"
            )
            if deferred and raw:
                raw, expansion = _expand_deferred_steps(
                    planner, question, raw, deferred, by_name,
                )
                tool_search.update(expansion)
        except ModelCallDenied:
            raise
        except Exception:
            raw = []

    steps = _build_steps(raw, by_name, strict=True) if raw else []
    if not steps and not model_chose_no_tools and hint.get("prefilled_step"):
        steps = _build_steps([hint["prefilled_step"]], by_name, strict=False)
    if not steps and not model_chose_no_tools and deterministic_fallback:
        steps = _build_steps(deterministic_plan(question, tools), by_name, strict=False)
    kept: list[PlanStep] = []
    for step in steps:
        if _normalize_step_arguments(step, question, by_name):
            kept.append(step)
    return Plan(steps=kept, question=question, tool_search=tool_search)


#: 像文件的路径：有扩展名，且不是以 / 结尾的目录。
_FILE_LIKE = re.compile(r"\.[A-Za-z0-9]{1,8}$")


def _normalize_step_arguments(step: PlanStep, question: str, by_name: dict[str, Any]) -> bool:
    """在计划进入执行前修正"工具与参数不匹配"的明显错误。

    * ``local_search_files`` 的 query 被填成整句问题 → 换成文件名关键词；
    * ``local_list_dir`` 拿到的是文件路径 → 改为 ``local_read_file``（列目录对文件
      没有意义，工具只会报 "is not a directory"，整轮就白跑）。
    """
    if step.tool == "local_list_dir":
        path = step.arguments.get("path")
        read_tool = by_name.get("local_read_file")
        if isinstance(path, str) and _FILE_LIKE.search(path.strip()) and read_tool is not None:
            step.tool = "local_read_file"
            step.arguments["__schema__"] = _schema_of(read_tool)
            step.description = step.description or f"读取 {path}"
            return True
    if step.tool != "local_search_files":
        return True
    return _normalize_search_arguments(step, question)


def _normalize_search_arguments(step: PlanStep, question: str) -> bool:
    """把不合适的搜索词换成真正的关键词；无法修正时返回 False（该步骤会被丢弃）。

    两种坏输入：整句问题（``desktop分析项目``）与转义残片（``"60.0)\\\\n"``）。
    两者都只会 0 命中，还会白耗一轮自动执行。
    """
    if step.tool != "local_search_files":
        return True
    query = step.arguments.get("query")
    if not isinstance(query, str):
        return True
    stripped = query.strip()
    if not stripped:
        return False
    looks_like_sentence = stripped == question.strip() or (
        len(stripped) > 12 and " " not in stripped and any("\u4e00" <= ch <= "\u9fff" for ch in stripped)
    )
    cleaned = normalize_query(stripped, question)
    if cleaned and cleaned != stripped and is_usable_query(cleaned):
        step.arguments["query"] = cleaned
        return True
    if looks_like_sentence:
        derived = search_query(question)
        if is_usable_query(derived) and derived != stripped:
            step.arguments["query"] = derived
            return True
        return False
    return is_usable_query(stripped)

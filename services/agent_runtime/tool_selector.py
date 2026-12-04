"""Dynamic tool selection for the Agent runtime.

The Agent runtime must be able to use tools that were registered *after* the
Agent was created, so the tool set cannot be compiled into the code. Instead
the bound tools are loaded at run time and turned into an LLM function-calling
schema.

Two selection modes are supported:

* **planner** — an LLM receives the schema and picks the tool plus the
  arguments. The planner is injected, so the runtime stays testable without a
  model and without a network call.
* **deterministic** — the fallback used when no planner is configured. It
  scores the tools against the question and always returns a stable answer,
  which keeps the runtime reproducible.

Both modes return the same shape, so the caller does not care which one ran.
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable, Protocol

#: A planner receives the question and the function schema, and returns the
#: selected tool name plus its arguments.
Planner = Callable[[str, list[dict[str, Any]]], dict[str, Any] | None]

_CJK = re.compile(r"[一-鿿]")
_LATIN = re.compile(r"[a-z0-9]+")
_TOKEN = re.compile(r"[一-鿿]|[a-z0-9]+")
#: Identifier-like tokens such as ``C-10086`` or a bare order number.
_IDENTIFIER = re.compile(r"[A-Za-z]{1,12}[-_]\d{2,}|\b\d{4,}\b")

#: Words that carry no routing signal. Without this filter a question like
#: "what is the deploy process" would score against every tool that happens
#: to mention "the".
_STOPWORDS = frozenset(
    """
    a an and are as at be by for from has have how in is it its of on or that the this to was what when where which who why will with
    的 了 是 在 和 与 及 或 有 无 也 就 都 还 很 更 最 一个 这个 那个 什么 怎么 如何 请问 吗 呢 啊
    """.split()
)


def tokenize(text: str) -> list[str]:
    """Split text into comparable tokens.

    Latin words are kept whole, CJK text is split into single characters
    because Chinese does not use spaces between words. Stopwords are dropped
    so they cannot carry routing signal.
    """
    if not text:
        return []
    lowered = text.lower()
    tokens: list[str] = []
    for match in _TOKEN.finditer(lowered):
        piece = match.group(0)
        if _CJK.match(piece):
            tokens.append(piece)
        else:
            tokens.extend(_LATIN.findall(piece))
    return [token for token in tokens if token not in _STOPWORDS]


def build_function_schema(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn bound tools into an OpenAI style function-calling schema."""
    schema: list[dict[str, Any]] = []
    for tool in tools:
        name = tool.get("name")
        if not name:
            continue
        parameters = tool.get("input_schema") or tool.get("inputSchema") or {"type": "object", "properties": {}}
        schema.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": tool.get("description", ""),
                    "parameters": parameters,
                },
            }
        )
    return schema


#: 常用核心工具：无论工具池多大都常驻完整 schema，否则模型连"先检索再提问"
#: 这类最基本的两步计划都拼不出来。
CORE_TOOL_NAMES = frozenset({
    "knowledge_search", "ask_user", "web_search", "web_fetch",
    "local_read_file", "local_list_dir", "local_search_files",
})

#: 目录里每个工具的简述长度：只够模型判断"是不是这个"，不足以当 schema 用。
CATALOG_DESCRIPTION_CHARS = 90
#: 目录最多列多少个名额，避免目录本身又变成一份巨型提示词。
CATALOG_MAX_TOOLS = 60


def defer_limit() -> int:
    """完整 schema 的常驻名额。0 表示关闭延迟加载，全量下发。"""
    raw = os.getenv("IPX_TOOL_DEFER_LIMIT", "20").strip()
    try:
        value = int(raw)
    except ValueError:
        return 20
    return max(0, min(value, 200))


def split_tool_pool(
    tools: list[dict[str, Any]],
    question: str,
    limit: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """把工具池拆成「常驻完整 schema」与「延迟加载目录」。

    延迟只影响模型第一轮看到的 schema 体积，不改变授权、风险或租户绑定：
    执行前仍由服务端按完整 schema 校验参数。工具池不大时不做拆分，避免为了
    省几百 token 引入一次额外的规划往返。

    @return ``(常驻工具, 延迟工具, 说明)``；说明里带名额、命中依据与省略数。
    """
    limit = defer_limit() if limit is None else limit
    trace: dict[str, Any] = {"limit": limit, "enabled": bool(limit), "deferred": 0, "catalog": 0}
    if limit <= 0 or len(tools) <= limit:
        trace["reason"] = "pool_below_limit" if limit > 0 else "disabled"
        return tools, [], trace

    by_name = {str(tool.get("name") or ""): tool for tool in tools}
    # 按池子原顺序取核心工具，避免 frozenset 的迭代顺序让提示词每次都变。
    core: list[dict[str, Any]] = [
        tool for tool in tools if str(tool.get("name") or "") in CORE_TOOL_NAMES
    ]
    # 剩余名额按与问题的相关度补满，剩下的进目录。相关度只用于排序，不用于过滤：
    # 进目录的工具仍然可以被模型选中。
    rest = [tool for tool in tools if tool not in core]
    rest.sort(key=lambda tool: -score_tool(question, tool))
    room = max(0, limit - len(core))
    core.extend(rest[:room])
    deferred = rest[room:]

    trace.update({
        "deferred": len(deferred),
        "catalog": min(len(deferred), CATALOG_MAX_TOOLS),
        "core": [str(tool.get("name") or "") for tool in core],
        "omitted": max(0, len(deferred) - CATALOG_MAX_TOOLS),
        "reason": "pool_above_limit",
    })
    return core, deferred, trace


def render_tool_catalog(
    deferred: list[dict[str, Any]], catalog_limit: int = CATALOG_MAX_TOOLS,
) -> str:
    """延迟工具的目录：只给名称与一句简述，外加获取完整参数的方式。

    没有这一层，模型只会看到少数常驻工具，永远想不到池子里还有别的东西。
    """
    if not deferred:
        return ""
    lines = [
        "## 其余可用工具（仅目录）",
        "下列工具同样已授权，但为节省上下文未下发完整参数。"
        "需要其中一个时，在计划里直接写出它的工具名与已知参数，平台会补全并校验剩余参数。",
    ]
    for tool in deferred[:catalog_limit]:
        name = str(tool.get("name") or "")
        description = str(tool.get("description") or "").strip().replace("\n", " ")
        if len(description) > CATALOG_DESCRIPTION_CHARS:
            description = description[:CATALOG_DESCRIPTION_CHARS] + "…"
        lines.append(f"- {name}：{description or '（无说明）'}")
    if len(deferred) > catalog_limit:
        lines.append(f"（另有 {len(deferred) - catalog_limit} 个工具未列出）")
    return "\n".join(lines)


def score_tool(question: str, tool: dict[str, Any]) -> int:
    """Score how well a tool matches the question.

    The score counts shared tokens between the question and the tool name plus
    description. It is intentionally simple and explainable: the Agent must be
    able to show *why* it picked a tool.
    """
    question_tokens = set(tokenize(question))
    if not question_tokens:
        return 0
    haystack = f"{tool.get('name', '')} {tool.get('description', '')}"
    tool_tokens = set(tokenize(haystack))
    return len(question_tokens & tool_tokens)


def _arguments_satisfy_schema(
    tool: dict[str, Any], question: str, arguments: dict[str, Any]
) -> bool:
    """Whether every required argument is present or derivable from the question."""
    schema = tool.get("input_schema") or tool.get("inputSchema") or {}
    properties = schema.get("properties") or {}
    identifier = _first_identifier(question)
    for name in schema.get("required") or []:
        value = arguments.get(name)
        if isinstance(value, str) and value.strip():
            continue
        if value not in (None, "", {}, []):
            continue
        spec = properties.get(name) or {}
        if spec.get("type") != "string":
            return False
        if name in {"question", "query"}:
            continue
        if name == "command" and extract_command(question):
            continue
        if name == "text" and extract_text(question):
            continue
        if name == "knowledge_base_id":
            # The run's selected knowledge base is injected by the platform.
            continue
        if "id" in name.lower() and identifier:
            continue
        return False
    return True


def can_derive_arguments(tool: dict[str, Any], question: str) -> bool:
    """Whether the required arguments of a tool can be filled from the question.

    A tool that needs an argument the question does not contain would fail the
    platform side schema validation, so the selector must not choose it.
    """
    return _arguments_satisfy_schema(tool, question, {})


def select_tool(
    question: str,
    tools: list[dict[str, Any]],
    planner: Planner | None = None,
) -> dict[str, Any] | None:
    """Select one tool and its arguments for the question.

    @param question the user question
    @param tools the tools bound to the Agent
    @param planner optional LLM planner; when it returns a usable choice it wins
    @return the selected tool plus arguments, or {@code None} when no tool applies
    """
    usable = [
        tool for tool in tools
        if tool.get("enabled", True)
        and (tool.get("name") != "local_run_command" or extract_command(question))
    ]
    if not usable:
        return None

    if planner is not None:
        try:
            choice = planner(question, build_function_schema(usable))
        except Exception:
            choice = None
        if choice and choice.get("name"):
            selected = next((tool for tool in usable if tool.get("name") == choice["name"]), None)
            arguments = choice.get("arguments") or {}
            if selected is not None and _arguments_satisfy_schema(selected, question, arguments):
                return {
                    "tool": selected,
                    "arguments": arguments,
                    "mode": "planner",
                }

    scored = sorted(
        ((score_tool(question, tool), index, tool) for index, tool in enumerate(usable)),
        key=lambda item: (-item[0], item[1]),
    )
    best_score, _, _ = scored[0]
    # A tool whose required argument is missing from the question would fail
    # the platform side schema validation, so a derivable tool always wins
    # over a better scoring one that cannot be called.
    derivable = [item for item in scored if can_derive_arguments(item[2], question)]
    if derivable:
        chosen_score, _, chosen = derivable[0]
        mode = "deterministic" if chosen_score == best_score and best_score > 0 else "fallback"
        return {"tool": chosen, "arguments": {}, "mode": mode}
    return None


#: 搜索类工具里出现这些词，说明整句问题被当成了文件名。
_SEARCH_INTENT_WORDS = (
    "分析", "查看", "看看", "列出", "读取", "搜索", "查找", "梳理", "总结", "介绍",
    "检查", "确认", "项目", "目录", "结构", "代码", "文件", "技术栈", "依赖", "模块",
    "架构", "工程", "仓库", "一下", "帮我", "请", "的", "吗", "呢",
)

#: 英文里不算"文件名"的高频词。
_SEARCH_STOP_WORDS = {
    "the", "a", "an", "and", "or", "of", "for", "please", "find", "search",
    "list", "read", "open", "show", "me", "what", "which", "how", "project",
    "code", "files", "file",
}

_SEARCH_TOKEN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-/]{1,}")


def search_query(question: str) -> str:
    """从问题里抽出可作为文件名的查询词，而不是把整句问题当 query。

    ``desktop分析项目`` 应该搜索 ``desktop``；直接把整句当文件名只会 0 命中，
    再让模型得出"没有这个目录"的错误结论。
    """
    text = (question or "").split("<workspace-files>", 1)[0].strip()
    if not text:
        return ""
    tokens = [
        token for token in _SEARCH_TOKEN.findall(text)
        if token.lower() not in _SEARCH_STOP_WORDS
    ]
    if tokens:
        unique = list(dict.fromkeys(tokens))
        # 长 token 更可能是路径/文件名；保留最多两个，避免查询过窄。
        unique.sort(key=len, reverse=True)
        return " ".join(unique[:2])[:120]
    # 纯中文：去掉意图词后剩下的片段才是要搜的关键词。
    stripped = text
    for word in _SEARCH_INTENT_WORDS:
        stripped = stripped.replace(word, " ")
    stripped = re.sub(r"[\s，。、：；！？,.:;!?]+", " ", stripped).strip()
    return (stripped or text)[:80]


def normalize_query(query: str, question: str = "") -> str:
    """把带 JSON 外壳/转义残渣的查询清理成可用的搜索词。

    模型常把上一步的工具结果片段塞进 query，例如
    ``"tests/test_native_engines.py"}}``——直接搜这个字符串几乎必然 0 命中。
    这里优先取出其中真正的路径/文件名；取不到就退回问题里的关键词。
    """
    text = (query or "").strip()
    if not text:
        return ""
    if is_usable_query(text) and not any(ch in text for ch in '{}[]"\\'):
        return text
    candidates = [
        token for token in _SEARCH_TOKEN.findall(text)
        if any(ch.isalpha() or "\u4e00" <= ch <= "\u9fff" for ch in token)
    ]
    if candidates:
        # 带扩展名/路径分隔符的 token 更可能是用户要的文件。
        candidates.sort(key=lambda token: ("." in token or "/" in token, len(token)), reverse=True)
        return candidates[0][:120]
    return search_query(question)


def build_arguments(tool: dict[str, Any], question: str) -> dict[str, Any]:
    """Derive tool arguments from the question for the deterministic mode.

    Only the properties the schema actually declares are filled, so the result
    always passes the platform side schema validation.

    Two rules, both explainable:

    * a ``question``/``query`` property receives the whole question
    * an identifier property (``*id``) receives an identifier found in the
      question, for example ``C-10086`` in "查询客户 C-10086 的资料"
    """
    schema = tool.get("input_schema") or tool.get("inputSchema") or {}
    properties = schema.get("properties") or {}
    arguments: dict[str, Any] = {}
    identifier = _first_identifier(question)
    # 搜索类工具要的是文件名/关键字，不是整句问题（整句只会 0 命中）。
    is_file_search = str(tool.get("name") or "") == "local_search_files"
    for name, spec in properties.items():
        if spec.get("type") != "string":
            continue
        if name in {"question", "query"}:
            arguments[name] = search_query(question) if is_file_search else question
        elif name == "command":
            command = extract_command(question)
            if command:
                arguments[name] = command
        elif name == "text":
            literal = extract_text(question)
            if literal:
                arguments[name] = literal
        elif identifier and ("id" in name.lower()):
            arguments[name] = identifier
    return arguments


_COMMAND_MARKERS = ("运行命令", "执行命令", "运行指令", "执行指令", "run command", "execute command")
#: "调用 local_run_command 执行：<命令>"。点名工具时冒号后的整段就是命令；
#: 只认工具名，避免把普通的"执行："误判成一条可执行命令。
_TOOL_COMMAND = re.compile(
    r"local_run_command\s*(?:(?:执行|运行|run|execute)\s*)?[：:]\s*(.+)",
    re.IGNORECASE | re.DOTALL,
)
_FENCED_COMMAND = re.compile(r"`([^`]+)`")
_QUOTED_COMMAND = re.compile(r"[“\"']([^”\"']{1,8192})[”\"']")
_QUOTED_LITERAL = re.compile(r"`([^`]{1,4000})`|[“\"'「『]([^”\"'」』]{1,4000})[”\"'」』]")


def extract_command(question: str) -> str:
    """The command a natural-language request names, if it is explicit.

    A command is only taken from an explicit quote or after a command marker;
    guessing from arbitrary prose would execute the wrong thing on a real
    computer, so an unclear request is left for the approval step to reject.
    """
    text = (question or "").strip()
    named = _TOOL_COMMAND.search(text)
    if named:
        command = named.group(1).strip()
        if command:
            return command
    quoted = _FENCED_COMMAND.search(text) or _QUOTED_COMMAND.search(text)
    if quoted:
        return quoted.group(1).strip()
    for marker in _COMMAND_MARKERS:
        index = text.find(marker)
        if index >= 0:
            command = text[index + len(marker):].strip(" ：:，,。.;；\n\t")
            if command:
                return command
    return ""


def extract_text(question: str) -> str:
    """要输入到界面上的字面文本，只取显式引号或反引号包裹的内容。

    输入类工具（``computer_type``）一旦猜错就会往用户正在用的窗口里写错内容，
    所以自然语言里的"把这句话打进去"不参与猜测；没有明确引用时留空，交给
    审批环节拒绝或由用户重述。
    """
    match = _QUOTED_LITERAL.search((question or "").strip())
    if not match:
        return ""
    return (match.group(1) or match.group(2) or "").strip()


def _first_identifier(text: str) -> str:
    """The first identifier-like token in the text, for example ``C-10086``."""
    match = _IDENTIFIER.search(text or "")
    return match.group(0) if match else ""


def is_usable_query(query: str) -> bool:
    """搜索词是否像"能命中的名字"，而不是转义残片。

    真实出现过 ``"60.0)\\\\n"`` 这种从文件正文里截出来的搜索词：字符几乎全是
    标点与转义，搜不到任何东西，却会白白消耗一轮自动执行。
    """
    text = (query or "").strip()
    if len(text) < 2:
        return False
    meaningful = sum(1 for ch in text if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")
    return meaningful >= 2 and meaningful / len(text) >= 0.5

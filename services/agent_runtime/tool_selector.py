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


def can_derive_arguments(tool: dict[str, Any], question: str) -> bool:
    """Whether the required arguments of a tool can be filled from the question.

    A tool that needs an argument the question does not contain would fail the
    platform side schema validation, so the selector must not choose it.
    """
    schema = tool.get("input_schema") or tool.get("inputSchema") or {}
    properties = schema.get("properties") or {}
    identifier = _first_identifier(question)
    for name in schema.get("required") or []:
        spec = properties.get(name) or {}
        if spec.get("type") != "string":
            return False
        if name in {"question", "query"}:
            continue
        if "id" in name.lower() and identifier:
            continue
        return False
    return True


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
    usable = [tool for tool in tools if tool.get("enabled", True)]
    if not usable:
        return None

    if planner is not None:
        try:
            choice = planner(question, build_function_schema(usable))
        except Exception:
            choice = None
        if choice and choice.get("name"):
            selected = next((tool for tool in usable if tool.get("name") == choice["name"]), None)
            if selected is not None:
                return {
                    "tool": selected,
                    "arguments": choice.get("arguments") or {},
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
    chosen = scored[0][2]
    return {"tool": chosen, "arguments": {}, "mode": "deterministic" if best_score > 0 else "fallback"}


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
    for name, spec in properties.items():
        if spec.get("type") != "string":
            continue
        if name in {"question", "query"}:
            arguments[name] = question
        elif identifier and ("id" in name.lower()):
            arguments[name] = identifier
    return arguments


def _first_identifier(text: str) -> str:
    """The first identifier-like token in the text, for example ``C-10086``."""
    match = _IDENTIFIER.search(text or "")
    return match.group(0) if match else ""

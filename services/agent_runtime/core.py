from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    handler: Callable[..., Any]


class ToolRegistry:
    """Explicit allow-list of tools available to an agent turn."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, name: str, description: str, handler: Callable[..., Any]) -> None:
        if not name or name in self._tools:
            raise ValueError(f"Tool name is empty or already registered: {name}")
        self._tools[name] = Tool(name, description, handler)

    def describe(self) -> list[dict[str, str]]:
        return [{"name": tool.name, "description": tool.description} for tool in self._tools.values()]

    def invoke(self, name: str, arguments: dict[str, Any]) -> Any:
        tool = self._tools.get(name)
        if tool is None:
            raise KeyError(f"Tool is not permitted: {name}")
        return tool.handler(**arguments)


def run_knowledge_agent(question: str, registry: ToolRegistry) -> dict[str, Any]:
    """First safe agent policy: a transparent plan with a single retrieval tool call."""
    result = registry.invoke("knowledge_search", {"question": question})
    if not result["citations"]:
        message = "我没有在当前知识库中找到足够相关的依据。"
    else:
        message = result["answer"]
    return {
        "answer": message,
        "plan": [{"step": 1, "action": "knowledge_search", "status": "completed"}],
        "tool_calls": [{"name": "knowledge_search", "arguments": {"question": question}}],
        "citations": result["citations"],
    }

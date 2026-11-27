from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    handler: Callable[..., Any]
    input_schema: dict[str, Any]
    requires_approval: bool = False


class ToolRegistry:
    """An explicit, schema-validated allow-list of tools for an agent turn."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(
        self,
        name: str,
        description: str,
        handler: Callable[..., Any],
        input_schema: dict[str, Any] | None = None,
        requires_approval: bool = False,
    ) -> None:
        if not name or name in self._tools:
            raise ValueError(f"Tool name is empty or already registered: {name}")
        schema = input_schema or {"type": "object", "properties": {}, "additionalProperties": False}
        if schema.get("type") != "object":
            raise ValueError("Tool input schema must be an object schema")
        self._tools[name] = Tool(name, description, handler, schema, requires_approval)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "inputSchema": tool.input_schema,
                "annotations": {"readOnlyHint": not tool.requires_approval, "destructiveHint": False},
            }
            for tool in self._tools.values()
        ]

    def invoke(self, name: str, arguments: dict[str, Any], *, approved: bool = False) -> Any:
        tool = self._tools.get(name)
        if tool is None:
            raise KeyError(f"Tool is not permitted: {name}")
        if tool.requires_approval and not approved:
            raise PermissionError(f"Tool requires human approval: {name}")
        properties = tool.input_schema.get("properties", {})
        missing = [field for field in tool.input_schema.get("required", []) if field not in arguments]
        unknown = [field for field in arguments if field not in properties]
        if missing:
            raise ValueError(f"Missing required tool arguments: {', '.join(missing)}")
        if unknown and tool.input_schema.get("additionalProperties") is False:
            raise ValueError(f"Unsupported tool arguments: {', '.join(unknown)}")
        return tool.handler(**arguments)


def run_knowledge_agent(question: str, registry: ToolRegistry) -> dict[str, Any]:
    """First safe agent policy: a transparent one-step plan with a read-only tool."""
    arguments = {"question": question}
    result = registry.invoke("knowledge_search", arguments)
    message = result["answer"] if result["citations"] else "我没有在当前知识库中找到足够相关的依据。"
    return {
        "answer": message,
        "plan": [{"step": 1, "action": "knowledge_search", "status": "completed"}],
        "tool_calls": [{"name": "knowledge_search", "arguments": arguments}],
        "citations": result["citations"],
    }

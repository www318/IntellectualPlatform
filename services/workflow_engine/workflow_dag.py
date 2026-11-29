from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

SUPPORTED = {"DATA_SET", "DATA_COPY", "DATA_MERGE", "DATA_SUM", "AGENT_QUERY"}
DATA_NODES = {"DATA_SET", "DATA_COPY", "DATA_MERGE", "DATA_SUM"}
CONDITIONS = {"equals", "not_equals", "truthy"}


def compile_definition(definition: dict[str, Any]) -> dict[str, Any]:
    nodes = definition.get("nodes")
    if not isinstance(nodes, list) or not nodes or len(nodes) > 100:
        raise ValueError("workflow must contain 1..100 nodes")
    by_id = {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not node["id"]:
            raise ValueError("each node requires a non-empty string id")
        if node["id"] in by_id:
            raise ValueError(f"duplicate node id: {node['id']}")
        if node.get("type") not in SUPPORTED:
            raise ValueError(f"unsupported node type: {node.get('type')}")
        retries = node.get("retry", {})
        attempts = int(retries.get("max_attempts", 1))
        timeout = float(node.get("timeout_seconds", 30))
        if not 1 <= attempts <= 8 or not 0 < timeout <= 3600:
            raise ValueError("retry attempts must be 1..8 and timeout must be 0..3600 seconds")
        condition = node.get("condition")
        if condition:
            if not isinstance(condition, dict) or condition.get("operator") not in CONDITIONS:
                raise ValueError("unsupported conditional operator")
            if not isinstance(condition.get("source"), str):
                raise ValueError("condition requires a source node")
        if node.get("compensate") and node["type"] not in {"DATA_SET", "DATA_COPY", "DATA_MERGE", "DATA_SUM"}:
            raise ValueError("compensation is only valid for registered data activities")
        if node["type"] == "AGENT_QUERY":
            data = node.get("data") or {}
            if not str(data.get("knowledge_base_id") or "").strip():
                raise ValueError(f"node {node['id']} requires data.knowledge_base_id")
            if not str(data.get("question") or "").strip():
                raise ValueError(f"node {node['id']} requires data.question")
        by_id[node["id"]] = node
    incoming = {key: set(node.get("depends_on", [])) for key, node in by_id.items()}
    for node_id, dependencies in incoming.items():
        missing = dependencies - by_id.keys()
        if missing:
            raise ValueError(f"node {node_id} depends on unknown nodes: {sorted(missing)}")
        if node_id in dependencies:
            raise ValueError(f"node {node_id} cannot depend on itself")
        condition = by_id[node_id].get("condition")
        if condition and condition["source"] not in dependencies:
            raise ValueError("condition source must be an explicit dependency")
    indegree = {key: len(value) for key, value in incoming.items()}
    children: dict[str, list[str]] = defaultdict(list)
    for child, parents in incoming.items():
        for parent in parents:
            children[parent].append(child)
    ready = deque(sorted(key for key, degree in indegree.items() if degree == 0))
    levels = []
    visited = 0
    while ready:
        level = list(ready)
        ready.clear()
        levels.append(level)
        visited += len(level)
        for key in level:
            for child in children[key]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    ready.append(child)
    if visited != len(nodes):
        raise ValueError("workflow dependency graph contains a cycle")
    return {"nodes": by_id, "levels": levels}


def condition_passes(condition: dict | None, dependencies: list[str], results: dict) -> bool:
    if not condition:
        return True
    source = condition.get("source")
    if source not in dependencies or source not in results:
        raise ValueError("condition source must refer to a completed dependency")
    value = results[source]
    op, expected = condition["operator"], condition.get("value")
    if op == "equals":
        return value == expected
    if op == "not_equals":
        return value != expected
    return bool(value)


def render_value(value: Any, results: dict[str, Any]) -> Any:
    if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        reference = value[2:-1]
        node_id, _, path = reference.partition(".")
        current = results.get(node_id)
        for key in path.split(".") if path else []:
            current = current.get(key) if isinstance(current, dict) else None
        return current
    if isinstance(value, dict):
        return {k: render_value(v, results) for k, v in value.items()}
    if isinstance(value, list):
        return [render_value(v, results) for v in value]
    return value

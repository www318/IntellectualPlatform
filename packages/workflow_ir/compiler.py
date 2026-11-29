"""IPX Flow 的工作流 IR 与 DAG 编译（文档 §9.1）。

Workflow Studio 产出 JSON，编译期必须拒绝以下情况，而不是留到运行期：

* 未知节点类型、重复 ID、依赖缺失、成环；
* 人工审批节点没有绑定具体操作/参数/审批人/有效期——这样的审批等于永久授权；
* 带外部副作用的节点被标记成确定性节点——Temporal 要求副作用只在 Activity 里执行。

编译产物 ``WorkflowIR`` 用内容哈希固定版本，调度器据此判断定义是否变化。
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Mapping

NODE_TYPES = frozenset(
    {"agent", "mcp_tool", "human_approval", "http", "query", "condition", "transform", "subworkflow"}
)
#: 会对外部系统产生副作用的节点类型。
SIDE_EFFECT_NODE_TYPES = frozenset({"mcp_tool", "http"})
MAX_NODES = 200
MAX_TIMEOUT_SECONDS = 3600.0


@dataclass(frozen=True, slots=True)
class Node:
    id: str
    type: str
    name: str = ""
    depends_on: tuple[str, ...] = ()
    config: Mapping[str, Any] = field(default_factory=dict)
    timeout_seconds: float = 30.0
    max_attempts: int = 1

    @property
    def side_effecting(self) -> bool:
        return self.type in SIDE_EFFECT_NODE_TYPES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "name": self.name,
            "depends_on": list(self.depends_on),
            "config": dict(self.config),
            "timeout_seconds": self.timeout_seconds,
            "max_attempts": self.max_attempts,
        }


@dataclass(frozen=True, slots=True)
class Edge:
    source: str
    target: str

    def to_dict(self) -> dict[str, str]:
        return {"source": self.source, "target": self.target}


@dataclass(frozen=True, slots=True)
class WorkflowIR:
    workflow_id: str
    version: int
    nodes: tuple[Node, ...]
    edges: tuple[Edge, ...]
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def node(self, node_id: str) -> Node:
        for node in self.nodes:
            if node.id == node_id:
                return node
        raise KeyError(f"unknown node: {node_id}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "version": self.version,
            "nodes": [node.to_dict() for node in self.nodes],
            "edges": [edge.to_dict() for edge in self.edges],
            "metadata": dict(self.metadata),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @property
    def ir_hash(self) -> str:
        return hashlib.sha256(self.to_json().encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class CompiledWorkflow:
    ir: WorkflowIR
    levels: tuple[tuple[str, ...], ...]
    order: tuple[str, ...]

    @property
    def entry_nodes(self) -> tuple[str, ...]:
        return self.levels[0] if self.levels else ()

    def to_dict(self) -> dict[str, Any]:
        return {"ir": self.ir.to_dict(), "levels": [list(level) for level in self.levels],
                "order": list(self.order), "ir_hash": self.ir.ir_hash}


def compile_workflow(definition: Mapping[str, Any]) -> CompiledWorkflow:
    workflow_id = definition.get("workflow_id")
    if not isinstance(workflow_id, str) or not workflow_id.strip():
        raise ValueError("workflow_id must be a non-empty string")
    version = int(definition.get("version", 1))
    if version < 1:
        raise ValueError("workflow version starts at 1")

    raw_nodes = definition.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise ValueError("workflow must contain at least one node")
    if len(raw_nodes) > MAX_NODES:
        raise ValueError(f"workflow must not exceed {MAX_NODES} nodes")

    nodes: dict[str, Node] = {}
    for raw in raw_nodes:
        node = _build_node(raw)
        if node.id in nodes:
            raise ValueError(f"duplicate node id: {node.id}")
        nodes[node.id] = node

    edges: list[Edge] = []
    incoming: dict[str, set[str]] = {}
    for node_id, node in nodes.items():
        missing = set(node.depends_on) - nodes.keys()
        if missing:
            raise ValueError(f"node {node_id} depends on unknown nodes: {sorted(missing)}")
        if node_id in node.depends_on:
            raise ValueError(f"node {node_id} cannot depend on itself")
        if len(set(node.depends_on)) != len(node.depends_on):
            raise ValueError(f"node {node_id} has duplicate dependencies")
        incoming[node_id] = set(node.depends_on)
        edges.extend(Edge(source=parent, target=node_id) for parent in node.depends_on)

    levels = _topological_levels(nodes, incoming)
    ir = WorkflowIR(
        workflow_id=workflow_id,
        version=version,
        nodes=tuple(nodes.values()),
        edges=tuple(edges),
        metadata=dict(definition.get("metadata") or {}),
    )
    return CompiledWorkflow(ir=ir, levels=tuple(tuple(level) for level in levels),
                            order=tuple(node_id for level in levels for node_id in level))


def _build_node(raw: Mapping[str, Any]) -> Node:
    if not isinstance(raw, Mapping):
        raise ValueError("each node must be an object")
    node_id = raw.get("id")
    if not isinstance(node_id, str) or not node_id or len(node_id) > 128:
        raise ValueError("each node requires a non-empty id of at most 128 chars")
    node_type = raw.get("type")
    if node_type not in NODE_TYPES:
        raise ValueError(f"unsupported node type: {node_type}")
    config = dict(raw.get("config") or {})
    timeout = float(raw.get("timeout_seconds", 30))
    if not 0 < timeout <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"node {node_id} timeout must be within 0..{MAX_TIMEOUT_SECONDS} seconds")
    attempts = int(raw.get("max_attempts", 1))
    if not 1 <= attempts <= 8:
        raise ValueError(f"node {node_id} max_attempts must be within 1..8")

    _validate_node_config(node_id, node_type, config)

    return Node(
        id=node_id,
        type=node_type,
        name=str(raw.get("name", "")),
        depends_on=tuple(raw.get("depends_on") or ()),
        config=config,
        timeout_seconds=timeout,
        max_attempts=attempts,
    )


def _validate_node_config(node_id: str, node_type: str, config: Mapping[str, Any]) -> None:
    if node_type in SIDE_EFFECT_NODE_TYPES and config.get("deterministic") is True:
        raise ValueError(
            f"node {node_id} has external side effects and cannot run in the deterministic workflow; "
            "declare it as an activity"
        )
    if node_type == "human_approval":
        operation = config.get("operation")
        approvers = config.get("approvers")
        ttl = config.get("ttl_seconds")
        if not isinstance(operation, str) or not operation.strip():
            raise ValueError(f"approval node {node_id} must bind a concrete operation")
        if not isinstance(approvers, list) or not approvers or not all(isinstance(a, str) and a for a in approvers):
            raise ValueError(f"approval node {node_id} must list approvers")
        if not isinstance(ttl, (int, float)) or isinstance(ttl, bool) or ttl <= 0:
            raise ValueError(f"approval node {node_id} must carry a positive ttl_seconds")
        if "params" not in config or not isinstance(config["params"], Mapping):
            raise ValueError(f"approval node {node_id} must bind the exact request params")
    if node_type == "condition" and not str(config.get("expression", "")).strip():
        raise ValueError(f"condition node {node_id} requires an expression")
    if node_type == "agent" and not str(config.get("agent_id", "")).strip():
        raise ValueError(f"agent node {node_id} requires agent_id")
    if node_type == "query" and not str(config.get("query", "")).strip():
        raise ValueError(f"query node {node_id} requires a query")
    if node_type == "subworkflow":
        if not str(config.get("workflow_id", "")).strip():
            raise ValueError(f"subworkflow node {node_id} requires workflow_id")
        if int(config.get("version", 0)) < 1:
            raise ValueError(f"subworkflow node {node_id} must pin a workflow version")


def _topological_levels(nodes: Mapping[str, Node], incoming: dict[str, set[str]]) -> list[list[str]]:
    indegree = {node_id: len(parents) for node_id, parents in incoming.items()}
    children: dict[str, list[str]] = defaultdict(list)
    for child, parents in incoming.items():
        for parent in parents:
            children[parent].append(child)
    ready = deque(sorted(node_id for node_id, degree in indegree.items() if degree == 0))
    levels: list[list[str]] = []
    visited = 0
    while ready:
        level = sorted(ready)
        ready.clear()
        levels.append(level)
        visited += len(level)
        for node_id in level:
            for child in children[node_id]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    ready.append(child)
    if visited != len(nodes):
        remaining = sorted(node_id for node_id, degree in indegree.items() if degree > 0)
        raise ValueError(f"workflow dependency graph contains a cycle: {remaining}")
    return levels

from __future__ import annotations

import json

import pytest

from packages.workflow_ir import compile_workflow


def definition() -> dict:
    return {
        "workflow_id": "supplier-review",
        "version": 3,
        "nodes": [
            {"id": "fetch", "type": "query", "config": {"query": "select * from suppliers"}},
            {"id": "research", "type": "agent", "depends_on": ["fetch"], "config": {"agent_id": "supplier-agent"}},
            {"id": "write", "type": "mcp_tool", "depends_on": ["research"], "config": {"tool": "erp.update"}},
            {
                "id": "approve",
                "type": "human_approval",
                "depends_on": ["write"],
                "config": {
                    "operation": "erp.update",
                    "approvers": ["cfo", "legal-lead"],
                    "ttl_seconds": 3600,
                    "params": {"amount": 10},
                },
            },
        ],
    }


def test_compile_produces_levels_and_stable_hash():
    compiled = compile_workflow(definition())
    assert compiled.levels == (("fetch",), ("research",), ("write",), ("approve",))
    assert compiled.order == ("fetch", "research", "write", "approve")
    assert compiled.ir.ir_hash == compile_workflow(definition()).ir.ir_hash
    assert compiled.ir.version == 3

    changed = definition()
    changed["nodes"][1]["config"]["agent_id"] = "other-agent"
    assert compile_workflow(changed).ir.ir_hash != compiled.ir.ir_hash
    json.loads(compiled.ir.to_json())


def test_cycle_unknown_dependency_and_duplicates_are_rejected():
    with pytest.raises(ValueError, match="cycle"):
        compile_workflow({"workflow_id": "w", "nodes": [
            {"id": "a", "type": "transform", "depends_on": ["b"]},
            {"id": "b", "type": "transform", "depends_on": ["a"]},
        ]})
    with pytest.raises(ValueError, match="unknown nodes"):
        compile_workflow({"workflow_id": "w", "nodes": [
            {"id": "a", "type": "transform", "depends_on": ["missing"]},
        ]})
    with pytest.raises(ValueError, match="duplicate node id"):
        compile_workflow({"workflow_id": "w", "nodes": [
            {"id": "a", "type": "transform"}, {"id": "a", "type": "transform"},
        ]})
    with pytest.raises(ValueError, match="self"):
        compile_workflow({"workflow_id": "w", "nodes": [
            {"id": "a", "type": "transform", "depends_on": ["a"]},
        ]})


def test_approval_node_must_bind_operation_approvers_params_and_expiry():
    def with_config(config: dict) -> dict:
        return {"workflow_id": "w", "nodes": [
            {"id": "approve", "type": "human_approval", "config": config},
        ]}

    with pytest.raises(ValueError, match="operation"):
        compile_workflow(with_config({"approvers": ["cfo"], "ttl_seconds": 60, "params": {}}))
    with pytest.raises(ValueError, match="approvers"):
        compile_workflow(with_config({"operation": "erp.update", "approvers": [], "ttl_seconds": 60, "params": {}}))
    with pytest.raises(ValueError, match="ttl_seconds"):
        compile_workflow(with_config({"operation": "erp.update", "approvers": ["cfo"], "ttl_seconds": 0, "params": {}}))
    with pytest.raises(ValueError, match="params"):
        compile_workflow(with_config({"operation": "erp.update", "approvers": ["cfo"], "ttl_seconds": 60}))


def test_side_effecting_nodes_cannot_be_marked_deterministic():
    with pytest.raises(ValueError, match="deterministic"):
        compile_workflow({"workflow_id": "w", "nodes": [
            {"id": "call", "type": "mcp_tool", "config": {"tool": "erp.update", "deterministic": True}},
        ]})


def test_node_config_contracts_are_checked():
    with pytest.raises(ValueError, match="expression"):
        compile_workflow({"workflow_id": "w", "nodes": [{"id": "c", "type": "condition", "config": {}}]})
    with pytest.raises(ValueError, match="agent_id"):
        compile_workflow({"workflow_id": "w", "nodes": [{"id": "a", "type": "agent", "config": {}}]})
    with pytest.raises(ValueError, match="workflow_id"):
        compile_workflow({"workflow_id": "w", "nodes": [{"id": "s", "type": "subworkflow", "config": {}}]})
    with pytest.raises(ValueError, match="unsupported node type"):
        compile_workflow({"workflow_id": "w", "nodes": [{"id": "x", "type": "shell"}]})
    with pytest.raises(ValueError, match="timeout"):
        compile_workflow({"workflow_id": "w", "nodes": [
            {"id": "x", "type": "transform", "timeout_seconds": 0},
        ]})

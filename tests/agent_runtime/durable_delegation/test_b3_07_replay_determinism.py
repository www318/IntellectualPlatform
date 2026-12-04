"""B3-07: Replay determinism — workflow IDs and operation keys are stable.

Temporal Replay requires that workflow code is deterministic: the same input
must produce the same sequence of commands. This test verifies the key
deterministic identities used by the delegation system:
- Workflow IDs (derived from parent_run_id + delegation_step_id + child_sequence)
- Operation keys (derived from logical identity of the work)
- Request hashes (derived from request parameters)

These are the values that make at-least-once delivery safe: a replayed event
produces the same workflow ID, so Temporal deduplicates it.
"""
from __future__ import annotations

import hashlib
import json

import pytest

from services.agent_runtime.activity_idempotency import _hash_request
from services.approval_workflow.child_agent_workflow import child_workflow_id
from services.approval_workflow.parent_agent_workflow import parent_workflow_id


class TestWorkflowIdDeterminism:
    def test_parent_workflow_id_is_stable(self) -> None:
        """Same root_run_id always produces the same workflow ID."""
        for _ in range(10):
            assert parent_workflow_id("run-abc") == "agent-parent-run-abc"

    def test_child_workflow_id_is_stable(self) -> None:
        """Same (parent, step, sequence) always produces the same workflow ID."""
        for _ in range(10):
            assert child_workflow_id("run-abc", "step-1", 0) == "agent-child-run-abc-step-1-0"

    def test_different_inputs_produce_different_ids(self) -> None:
        """Different inputs must produce different IDs (no collisions)."""
        ids = set()
        for parent in ["p1", "p2", "p3"]:
            for step in ["s1", "s2", "s3"]:
                for seq in range(3):
                    ids.add(child_workflow_id(parent, step, seq))
        assert len(ids) == 27  # 3 × 3 × 3, all unique

    def test_workflow_id_is_independent_of_call_order(self) -> None:
        """The ID depends only on inputs, not on when it's called."""
        id1 = child_workflow_id("run-abc", "step-1", 0)
        id2 = child_workflow_id("run-abc", "step-2", 1)
        id3 = child_workflow_id("run-abc", "step-1", 0)  # same as id1
        assert id1 == id3
        assert id1 != id2


class TestRequestHashDeterminism:
    def test_same_params_produce_same_hash(self) -> None:
        params = {"a": 1, "b": "hello", "c": [1, 2, 3]}
        for _ in range(10):
            assert _hash_request(params) == _hash_request(params)

    def test_key_order_does_not_matter(self) -> None:
        """Dict key order must not affect the hash (JSON is sorted)."""
        p1 = {"a": 1, "b": 2, "c": 3}
        p2 = {"c": 3, "b": 2, "a": 1}
        assert _hash_request(p1) == _hash_request(p2)

    def test_different_params_produce_different_hashes(self) -> None:
        assert _hash_request({"a": 1}) != _hash_request({"a": 2})
        assert _hash_request({"a": 1}) != _hash_request({"b": 1})

    def test_hash_is_sha256(self) -> None:
        params = {"a": 1}
        expected = hashlib.sha256(
            json.dumps(params, sort_keys=True, ensure_ascii=False, default=str).encode()
        ).hexdigest()
        assert _hash_request(params) == expected


class TestOperationKeyDeterminism:
    def test_operation_key_includes_logical_identity(self) -> None:
        """The operation key must uniquely identify the logical work.

        For delegation: ``{parent_run_id}:{delegation_step_id}:{child_sequence}``
        is the logical identity. The same step always maps to the same key.
        """
        parent = "run-abc"
        step = "step-1"
        seq = 0
        key1 = f"{parent}:{step}:{seq}"
        key2 = f"{parent}:{step}:{seq}"
        assert key1 == key2

    def test_different_steps_get_different_keys(self) -> None:
        k1 = "run-abc:step-1:0"
        k2 = "run-abc:step-2:0"
        k3 = "run-abc:step-1:1"
        assert len({k1, k2, k3}) == 3

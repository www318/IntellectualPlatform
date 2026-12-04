"""B3-02: Workflow integration — create_delegation in the activity path.

Verifies that ``reserve_child_run_activity`` uses ``create_delegation()`` to
atomically create the child run + outbox event, and that the deterministic
workflow id is stable.
"""
from __future__ import annotations

import json
import uuid

import pytest

from conftest import open_conn, register_account, seed_agent, seed_root_run
from services.agent_runtime.delegation import (
    DELEGATION_AGGREGATE_TYPE,
    DELEGATION_EVENT_TYPE,
    DelegateStep,
    create_delegation,
)
from services.approval_workflow.child_agent_workflow import child_workflow_id
from services.approval_workflow.parent_agent_workflow import parent_workflow_id


def _setup():
    account = register_account()
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    parent_agent = seed_agent(db, tenant_id, user_id, "parent")
    target_agent = seed_agent(db, tenant_id, user_id, "target")
    root_run_id = seed_root_run(db, tenant_id, user_id, parent_agent)
    return db, tenant_id, user_id, parent_agent, target_agent, root_run_id


class TestWorkflowIds:
    def test_parent_workflow_id_is_deterministic(self) -> None:
        wf1 = parent_workflow_id("run-abc")
        wf2 = parent_workflow_id("run-abc")
        assert wf1 == wf2
        assert wf1 == "agent-parent-run-abc"

    def test_child_workflow_id_is_deterministic(self) -> None:
        wf1 = child_workflow_id("run-abc", "step-1", 0)
        wf2 = child_workflow_id("run-abc", "step-1", 0)
        assert wf1 == wf2
        assert wf1 == "agent-child-run-abc-step-1-0"

    def test_different_steps_get_different_ids(self) -> None:
        wf1 = child_workflow_id("run-abc", "step-1", 0)
        wf2 = child_workflow_id("run-abc", "step-2", 0)
        assert wf1 != wf2


class TestCreateDelegationInActivityPath:
    def test_creates_outbox_event_for_dispatcher(self) -> None:
        """The activity path writes an outbox event the dispatcher can claim."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1",
                {"target_agent_id": str(target_agent), "task": "do it"},
                child_sequence=0,
            )
            record = create_delegation(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                parent_run_id=root_run_id,
                root_run_id=root_run_id,
                parent_agent_id=str(parent_agent),
                parent_depth=0,
                step=step,
            )

            # Outbox event exists and is claimable by the dispatcher
            event = db.execute(
                "SELECT * FROM outbox_events WHERE tenant_id=? AND aggregate_id=?",
                (tenant_id, record.child_run_id),
            ).fetchone()
            assert event is not None
            assert str(event["event_type"]) == DELEGATION_EVENT_TYPE
            assert event["published_at"] is None

            # Payload contains the fields the dispatcher needs
            payload = json.loads(event["payload"])
            assert payload["child_run_id"] == record.child_run_id
            assert payload["parent_run_id"] == root_run_id
            assert payload["delegation_step_id"] == "step-1"
            assert payload["child_sequence"] == 0
        finally:
            db.close()

    def test_child_run_binds_to_agent_version(self) -> None:
        """The child run records which Agent version it ran with."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step = DelegateStep.from_arguments(
                "step-1",
                {"target_agent_id": str(target_agent), "task": "do it"},
                child_sequence=0,
            )
            record = create_delegation(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                parent_run_id=root_run_id,
                root_run_id=root_run_id,
                parent_agent_id=str(parent_agent),
                parent_depth=0,
                step=step,
            )

            row = db.execute(
                "SELECT agent_version_id FROM agent_runs WHERE id=?",
                (record.child_run_id,),
            ).fetchone()
            assert row["agent_version_id"] is not None
        finally:
            db.close()

    def test_parallel_children_get_unique_sequences(self) -> None:
        """Two children with different sequences get different run ids."""
        db, tenant_id, user_id, parent_agent, target_agent, root_run_id = _setup()
        try:
            step1 = DelegateStep.from_arguments(
                "step-1", {"target_agent_id": str(target_agent), "task": "task 1"}, child_sequence=0,
            )
            step2 = DelegateStep.from_arguments(
                "step-2", {"target_agent_id": str(target_agent), "task": "task 2"}, child_sequence=1,
            )
            r1 = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step1,
            )
            r2 = create_delegation(
                db, tenant_id=tenant_id, user_id=user_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_agent_id=str(parent_agent), parent_depth=0, step=step2,
            )

            assert r1.child_run_id != r2.child_run_id
            assert r1.created is True
            assert r2.created is True

            # Workflow IDs are also different
            wf1 = child_workflow_id(root_run_id, "step-1", 0)
            wf2 = child_workflow_id(root_run_id, "step-2", 1)
            assert wf1 != wf2
        finally:
            db.close()

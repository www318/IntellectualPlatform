"""Counting limits: depth, direct children, total runs, concurrency.

Three different numbers get conflated constantly, and the tests keep them
apart: direct children of one parent, every run in the tree, and how many
children may be live at once.
"""

from __future__ import annotations

import concurrent.futures

import pytest

from services.agent_runtime.delegation_errors import DelegationLimitExceeded
from services.agent_runtime.delegation_limits import (
    check_delegation_limits,
    count_active_children,
    count_direct_children,
    count_tree_runs,
    lock_parent_for_delegation,
)
from services.agent_runtime.delegation_policy import DelegationPolicy
from conftest import open_conn, seed_agent, seed_child_run, seed_root_run


def _setup():
    from conftest import register_account

    account = register_account("Delegation Limits Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    db = open_conn(tenant_id)
    agent_id = seed_agent(db, tenant_id, user_id)
    root_run_id = seed_root_run(db, tenant_id, user_id, agent_id)
    return db, tenant_id, user_id, agent_id, root_run_id


# --------------------------------------------------------------------------
# Depth
# --------------------------------------------------------------------------

def test_depth_is_refused_past_the_ceiling() -> None:
    db, tenant_id, user_id, agent_id, root_run_id = _setup()
    try:
        policy = DelegationPolicy(max_depth=2)
        # Root (depth 0) creating a child at depth 1: fine.
        check_delegation_limits(
            db, tenant_id=tenant_id, parent_run_id=root_run_id, root_run_id=root_run_id,
            parent_depth=0, policy=policy, child_sequence=0,
        )
        # A depth-2 parent creating a depth-3 child: refused.
        with pytest.raises(DelegationLimitExceeded) as failure:
            check_delegation_limits(
                db, tenant_id=tenant_id, parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_depth=2, policy=policy, child_sequence=0,
            )
        assert failure.value.kind == "depth"
    finally:
        db.close()


def test_two_levels_of_delegation_are_allowed_then_the_third_is_not() -> None:
    db, tenant_id, user_id, agent_id, root_run_id = _setup()
    try:
        policy = DelegationPolicy(max_depth=2)
        child = seed_child_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            parent_run_id=root_run_id, root_run_id=root_run_id, step_id="s1", depth=1,
        )
        grandchild = seed_child_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            parent_run_id=child, root_run_id=root_run_id, step_id="s2", depth=2,
        )
        with pytest.raises(DelegationLimitExceeded):
            check_delegation_limits(
                db, tenant_id=tenant_id, parent_run_id=grandchild, root_run_id=root_run_id,
                parent_depth=2, policy=policy, child_sequence=0,
            )
    finally:
        db.close()


# --------------------------------------------------------------------------
# Children vs. total runs
# --------------------------------------------------------------------------

def test_direct_children_and_total_runs_are_different_counts() -> None:
    db, tenant_id, user_id, agent_id, root_run_id = _setup()
    try:
        child = seed_child_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            parent_run_id=root_run_id, root_run_id=root_run_id, step_id="s1", depth=1,
        )
        seed_child_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            parent_run_id=root_run_id, root_run_id=root_run_id, step_id="s2", sequence=1, depth=1,
        )
        seed_child_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            parent_run_id=child, root_run_id=root_run_id, step_id="s3", depth=2,
        )
        # Root has 2 direct children but the tree holds 4 runs (root + 3).
        assert count_direct_children(db, tenant_id, root_run_id) == 2
        assert count_tree_runs(db, tenant_id, root_run_id) == 4
    finally:
        db.close()


def test_max_children_is_per_parent_not_per_tree() -> None:
    db, tenant_id, user_id, agent_id, root_run_id = _setup()
    try:
        policy = DelegationPolicy(max_children=2, max_total_runs=100, max_depth=4)
        for sequence in range(2):
            seed_child_run(
                db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                step_id=f"s{sequence}", sequence=sequence, depth=1,
            )
        with pytest.raises(DelegationLimitExceeded) as failure:
            check_delegation_limits(
                db, tenant_id=tenant_id, parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_depth=0, policy=policy, child_sequence=2,
            )
        assert failure.value.kind == "children"
    finally:
        db.close()


def test_max_total_runs_spans_the_whole_tree() -> None:
    db, tenant_id, user_id, agent_id, root_run_id = _setup()
    try:
        policy = DelegationPolicy(max_children=50, max_total_runs=3, max_depth=4)
        seed_child_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            parent_run_id=root_run_id, root_run_id=root_run_id, step_id="s1", depth=1,
        )
        seed_child_run(
            db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
            parent_run_id=root_run_id, root_run_id=root_run_id, step_id="s2", sequence=1, depth=1,
        )
        # Root + 2 children = 3 runs; the third child would make 4.
        with pytest.raises(DelegationLimitExceeded) as failure:
            check_delegation_limits(
                db, tenant_id=tenant_id, parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_depth=0, policy=policy, child_sequence=2,
            )
        assert failure.value.kind == "total_runs"
    finally:
        db.close()


# --------------------------------------------------------------------------
# Concurrency
# --------------------------------------------------------------------------

def test_concurrent_children_are_capped() -> None:
    db, tenant_id, user_id, agent_id, root_run_id = _setup()
    try:
        policy = DelegationPolicy(max_concurrent_children=2, max_children=50, max_total_runs=50)
        for sequence in range(2):
            seed_child_run(
                db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                step_id=f"s{sequence}", sequence=sequence, depth=1, status="running",
            )
        assert count_active_children(db, tenant_id, root_run_id) == 2
        with pytest.raises(DelegationLimitExceeded) as failure:
            check_delegation_limits(
                db, tenant_id=tenant_id, parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_depth=0, policy=policy, child_sequence=2,
            )
        assert failure.value.kind == "concurrency"
    finally:
        db.close()


def test_a_finished_child_frees_its_concurrency_slot() -> None:
    db, tenant_id, user_id, agent_id, root_run_id = _setup()
    try:
        policy = DelegationPolicy(max_concurrent_children=2, max_children=50, max_total_runs=50)
        for sequence, status in enumerate(("completed", "running", "failed")):
            seed_child_run(
                db, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                step_id=f"s{sequence}", sequence=sequence, depth=1, status=status,
            )
        # Two are terminal, so only one slot is held.
        assert count_active_children(db, tenant_id, root_run_id) == 1
        check_delegation_limits(
            db, tenant_id=tenant_id, parent_run_id=root_run_id, root_run_id=root_run_id,
            parent_depth=0, policy=policy, child_sequence=3,
        )
    finally:
        db.close()


def test_concurrency_slots_are_not_oversubscribed_under_parallel_creates() -> None:
    """The count must be taken under a lock, not read and then written after.

    Twenty parallel creators against a 3-slot parent: exactly 3 may create a
    live child. Without the parent row lock this is the same read-then-write
    race as an unguarded budget check.
    """
    db, tenant_id, user_id, agent_id, root_run_id = _setup()
    policy = DelegationPolicy(
        max_concurrent_children=3, max_children=50, max_total_runs=200, max_depth=2,
    )
    db.close()

    def attempt(index: int) -> str:
        conn = open_conn(tenant_id)
        try:
            parent = lock_parent_for_delegation(conn, tenant_id, root_run_id)
            assert parent is not None
            check_delegation_limits(
                conn, tenant_id=tenant_id, parent_run_id=root_run_id, root_run_id=root_run_id,
                parent_depth=0, policy=policy, child_sequence=index,
            )
            seed_child_run(
                conn, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
                parent_run_id=root_run_id, root_run_id=root_run_id,
                step_id=f"parallel-{index}", sequence=index, depth=1, status="running",
            )
            conn.commit()
            return "created"
        except DelegationLimitExceeded:
            conn.rollback()
            return "rejected"
        finally:
            conn.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        outcomes = list(pool.map(attempt, range(20)))

    check = open_conn(tenant_id)
    try:
        assert outcomes.count("created") == 3, outcomes
        assert count_active_children(check, tenant_id, root_run_id) == 3
    finally:
        check.close()

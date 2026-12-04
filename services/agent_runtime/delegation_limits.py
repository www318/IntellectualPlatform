"""Counting limits: depth, children, total runs, concurrency.

Policy says how many are allowed. This module counts how many exist and
compares — and it counts *inside* the caller's transaction, on rows that have
been locked, because a count read outside the transaction is a guess.

Two separate numbers get conflated constantly:

``max_children``
    Direct children of one parent. ``Root -> A`` and ``Root -> B`` is 2.

``max_total_runs``
    Every run in the whole tree. ``Root -> A -> A1`` is 3 runs but 2 children.

``max_concurrent_children``
    How many of a parent's children may be live at once. This is a *slot*
    system: a child holds a slot from creation until it reaches a terminal
    state, and the slot is what the count checks. Counting rows with
    ``status='running'`` and then inserting is the same read-then-write race as
    an unguarded budget check.
"""

from __future__ import annotations

import logging
from typing import Any

from services.agent_runtime.delegation_errors import DelegationLimitExceeded
from services.agent_runtime.delegation_policy import DelegationPolicy

logger = logging.getLogger("ipx.delegation_limits")

#: Run states that do not hold a concurrency slot.
TERMINAL_RUN_STATES = frozenset({
    "completed", "failed", "cancelled", "canceled", "timed_out", "succeeded",
})


def count_direct_children(db, tenant_id: str, parent_run_id: str) -> int:
    row = db.execute(
        "SELECT COUNT(*) AS total FROM agent_runs WHERE tenant_id=? AND parent_run_id=?",
        (tenant_id, parent_run_id),
    ).fetchone()
    return int(row["total"] if row else 0)


def count_tree_runs(db, tenant_id: str, root_run_id: str) -> int:
    """Every run in the task tree, roots and descendants alike.

    ``root_run_id`` is written at creation and inherited down the chain, so this
    is one equality predicate instead of a recursive walk.
    """
    row = db.execute(
        "SELECT COUNT(*) AS total FROM agent_runs WHERE tenant_id=? AND (id=? OR root_run_id=?)",
        (tenant_id, root_run_id, root_run_id),
    ).fetchone()
    return int(row["total"] if row else 0)


def count_active_children(db, tenant_id: str, parent_run_id: str) -> int:
    """Children of one parent that are still holding a concurrency slot."""
    row = db.execute(
        "SELECT COUNT(*) AS total FROM agent_runs "
        "WHERE tenant_id=? AND parent_run_id=? AND status NOT IN ({})".format(
            ",".join("?" * len(TERMINAL_RUN_STATES))
        ),
        (tenant_id, parent_run_id, *sorted(TERMINAL_RUN_STATES)),
    ).fetchone()
    return int(row["total"] if row else 0)


def check_delegation_limits(
    db,
    *,
    tenant_id: str,
    parent_run_id: str,
    root_run_id: str,
    parent_depth: int,
    policy: DelegationPolicy,
    child_sequence: int,
) -> dict[str, int]:
    """Refuse a delegation that would break a count limit.

    Returns the counters it measured so the caller can record them. Every read
    here happens in the caller's transaction and, for the concurrency check, on
    a locked parent row — see :func:`lock_parent_for_delegation`.
    """
    child_depth = int(parent_depth) + 1
    if child_depth > policy.max_depth:
        raise DelegationLimitExceeded(
            f"Delegation depth limit ({policy.max_depth}) reached",
            kind="depth",
        )
    if int(child_sequence) >= policy.max_children:
        raise DelegationLimitExceeded(
            f"Child limit ({policy.max_children}) reached for this parent",
            kind="children",
        )

    total_runs = count_tree_runs(db, tenant_id, root_run_id)
    if total_runs >= policy.max_total_runs:
        raise DelegationLimitExceeded(
            f"Run budget ({policy.max_total_runs}) exhausted for this task",
            kind="total_runs",
        )

    active = count_active_children(db, tenant_id, parent_run_id)
    if active >= policy.max_concurrent_children:
        raise DelegationLimitExceeded(
            f"Concurrent child limit ({policy.max_concurrent_children}) reached",
            kind="concurrency",
        )

    return {
        "child_depth": child_depth,
        "direct_children": count_direct_children(db, tenant_id, parent_run_id),
        "total_runs": total_runs,
        "active_children": active,
    }


def lock_parent_for_delegation(db, tenant_id: str, parent_run_id: str) -> dict[str, Any] | None:
    """Lock the parent run row so the concurrency count cannot race.

    Two delegations from the same parent that both read ``active = 2`` and both
    insert is exactly the oversubscription this prevents. ``FOR UPDATE`` makes
    the second wait until the first has committed, at which point its count is
    accurate.

    Returns the locked parent row, or ``None`` when the parent does not exist.
    """
    row = db.execute(
        "SELECT id,parent_run_id,root_run_id,delegation_depth,status "
        "FROM agent_runs WHERE id=? AND tenant_id=? FOR UPDATE",
        (parent_run_id, tenant_id),
    ).fetchone()
    return dict(row) if row is not None else None


__all__ = [
    "check_delegation_limits",
    "lock_parent_for_delegation",
    "count_direct_children",
    "count_tree_runs",
    "count_active_children",
    "TERMINAL_RUN_STATES",
]

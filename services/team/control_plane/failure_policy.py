"""Team failure policy and recovery.

Defines failure strategies and retry semantics. Retries create new attempts
(never overwrite existing execution records).
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any

logger = logging.getLogger("ipx.team.failure_policy")


class FailureStrategy(str, Enum):
    FAIL_FAST = "fail_fast"
    CONTINUE = "continue"
    RETRY = "retry"
    REPLAN = "replan"
    REQUIRE_HUMAN = "require_human"


@dataclass(frozen=True)
class TeamFailurePolicy:
    """Failure handling policy for a team run."""

    on_agent_failure: FailureStrategy = FailureStrategy.RETRY
    on_critical_failure: FailureStrategy = FailureStrategy.REQUIRE_HUMAN
    on_optional_task_failure: FailureStrategy = FailureStrategy.CONTINUE
    on_budget_exceeded: FailureStrategy = FailureStrategy.FAIL_FAST
    max_retries: int = 3

    def may_retry(self, attempt_number: int) -> bool:
        return attempt_number < self.max_retries


def decide_failure_action(
    policy: TeamFailurePolicy,
    *,
    failure_type: str,
    is_critical: bool = False,
    is_optional: bool = False,
) -> FailureStrategy:
    """Decide how to handle a failure based on policy."""
    if failure_type == "budget_exceeded":
        return policy.on_budget_exceeded
    if is_critical:
        return policy.on_critical_failure
    if is_optional:
        return policy.on_optional_task_failure
    return policy.on_agent_failure


def create_retry_attempt(
    db,
    *,
    tenant_id: str,
    team_task_id: str,
    previous_attempt_id: str,
    failure_reason: str,
    retry_reason: str = "",
) -> str:
    """Create a new attempt record. Never overwrites the previous attempt.

    Returns the new child_run_id placeholder (to be filled when the new run starts).
    """
    now = datetime.now(timezone.utc)
    new_attempt_id = str(uuid.uuid4())

    # Read the original task
    row = db.execute(
        "SELECT * FROM agent_team_tasks WHERE id=? AND tenant_id=?",
        (team_task_id, tenant_id),
    ).fetchone()
    if row is None:
        raise ValueError(f"Team Task {team_task_id} not found")

    # Increment attempt_number on the task
    db.execute(
        "UPDATE agent_team_tasks SET attempt_number=attempt_number+1, "
        "previous_attempt_id=?, state='PENDING', error='', started_at=NULL, completed_at=NULL "
        "WHERE id=? AND tenant_id=?",
        (previous_attempt_id, team_task_id, tenant_id),
    )

    # Write audit event
    try:
        import json
        db.execute(
            "INSERT INTO agent_team_events(id,tenant_id,team_run_id,event_type,payload) "
            "VALUES(?,?,?,?,?::jsonb)",
            (
                str(uuid.uuid4()), tenant_id, str(row["team_run_id"]),
                "team.task.retry",
                json.dumps({
                    "team_task_id": team_task_id,
                    "previous_attempt_id": previous_attempt_id,
                    "new_attempt_id": new_attempt_id,
                    "failure_reason": failure_reason[:500],
                    "retry_reason": retry_reason[:500],
                }, ensure_ascii=False, default=str),
            ),
        )
    except Exception:
        logger.debug("event write failed (non-fatal)", exc_info=True)

    return new_attempt_id

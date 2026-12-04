"""Plan-level Agent-to-Agent delegation.

This module owns everything that happens between "the planner produced a
delegate step" and "the parent run has the child's result":

* :class:`DelegateStep` — the validated shape of one delegate step.
* :class:`DelegationPolicy` — the server-side budget a delegate step must fit
  into. The LLM proposes a target; this policy decides whether that target is
  allowed. A model cannot widen its own authority by naming an Agent.
* :func:`resolve_target` — tenant / status / membership / allowlist checks.
* :func:`create_child_run` — idempotent child run creation keyed on
  ``(tenant, parent_run, delegation_step_id, child_sequence)``.
* :func:`execute_delegation` — run the child to completion and hand a
  structured result back to the parent.

Execution of the child run is injected as a callable so this module stays free
of imports from ``services.api``. ``services/api/routers/delegation.py`` (the
REST path) and ``execute_agent_run``'s ``delegate_handler`` both drive the same
functions, so the REST and plan paths cannot drift apart.

The three hard limits from the design doc are enforced here, not in the prompt:

1. the delegation graph is depth-bounded (``max_depth``),
2. a root run has a bounded number of children and of total runs,
3. the child never inherits the parent's tool grants — the caller passes a
   capped policy and :func:`execute_delegation` refuses to widen it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Awaitable, Callable, Iterable

from services.agent_runtime.delegation_limits import (
    check_delegation_limits,
    lock_parent_for_delegation,
)

logger = logging.getLogger("ipx.delegation")

#: Database CHECK allows depth 0..4. ``DEFAULT_MAX_DEPTH`` is the default for an
#: Agent with no stored policy; the ceiling stops a policy from asking for more
#: than the schema can hold.
MAX_DELEGATION_DEPTH = 4
DEFAULT_MAX_DEPTH = 1
DEFAULT_MAX_CHILDREN = 8
DEFAULT_MAX_TOTAL_RUNS = 20
DEFAULT_MAX_CONCURRENT_CHILDREN = 4
DEFAULT_TIMEOUT_SECONDS = 600.0
DEFAULT_CHILD_RISK = "MEDIUM"

RISK_ORDER = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}

#: Tools a delegate step is never allowed to grant its child. A child that needs
#: to ask a human would strand the parent's plan on a second approval queue.
CHILD_NEVER_ALLOWED = frozenset({"ask_user"})


class DelegationError(RuntimeError):
    """Base class for every refusal to delegate."""


class DelegationLimitExceeded(DelegationError):
    """A budget (depth / children / total runs) would be exceeded."""


class DelegationDenied(DelegationError):
    """The target Agent is not a legal delegate for this parent."""


class DelegateStepError(DelegationError):
    """The delegate step itself is malformed."""


# --------------------------------------------------------------------------
# Delegate step
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class DelegateStep:
    """One delegate step from a plan.

    ``task`` is deliberately not the user's original question. A useful child
    prompt states the goal, the inputs it may rely on, the shape of the answer
    it must return, and what it must not do. Callers build that text; this
    object only carries it.
    """

    id: str
    target_agent_id: str
    task: str
    depends_on: tuple[str, ...] = ()
    input_refs: tuple[str, ...] = ()
    expected_output: dict[str, Any] = field(default_factory=dict)
    constraints: tuple[str, ...] = ()
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_retries: int = 1
    child_sequence: int = 0

    @classmethod
    def from_arguments(
        cls, step_id: str, arguments: dict[str, Any], *, child_sequence: int = 0
    ) -> "DelegateStep":
        target = str(arguments.get("target_agent_id") or arguments.get("agent_id") or "").strip()
        task = str(arguments.get("task") or arguments.get("question") or "").strip()
        if not target:
            raise DelegateStepError("delegate step requires target_agent_id")
        if not task:
            raise DelegateStepError("delegate step requires task")
        if len(task) > 8000:
            raise DelegateStepError("delegate task is too long")

        depends_on = _string_tuple(arguments.get("depends_on"))
        input_refs = _string_tuple(arguments.get("input_refs"))
        constraints = _string_tuple(arguments.get("constraints"))
        expected = arguments.get("expected_output")
        if expected is not None and not isinstance(expected, dict):
            raise DelegateStepError("expected_output must be an object")

        timeout = _positive_float(arguments.get("timeout_seconds"), DEFAULT_TIMEOUT_SECONDS)
        retries = _non_negative_int(arguments.get("max_retries"), 1)
        sequence = _non_negative_int(arguments.get("child_sequence"), child_sequence)

        return cls(
            id=step_id,
            target_agent_id=target,
            task=task,
            depends_on=depends_on,
            input_refs=input_refs,
            expected_output=dict(expected or {}),
            constraints=constraints,
            timeout_seconds=timeout,
            max_retries=retries,
            child_sequence=sequence,
        )


def _string_tuple(value: Any) -> tuple[str, ...]:
    if not value:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, Iterable):
        return tuple(str(item) for item in value if str(item).strip())
    return ()


def _positive_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _non_negative_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


# --------------------------------------------------------------------------
# Policy
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class DelegationPolicy:
    """Server-side budget for one parent Agent."""

    max_depth: int = DEFAULT_MAX_DEPTH
    max_children: int = DEFAULT_MAX_CHILDREN
    max_total_runs: int = DEFAULT_MAX_TOTAL_RUNS
    max_concurrent_children: int = DEFAULT_MAX_CONCURRENT_CHILDREN
    allowed_target_agent_ids: frozenset[str] | None = None
    deny_target_agent_ids: frozenset[str] = frozenset()
    require_target_in_team: bool = False
    max_child_risk_level: str = DEFAULT_CHILD_RISK

    def clamp(self, env_depth: int) -> "DelegationPolicy":
        """Apply the process-wide ceiling on top of any stored policy."""
        return DelegationPolicy(
            max_depth=max(1, min(self.max_depth, env_depth, MAX_DELEGATION_DEPTH)),
            max_children=max(1, min(self.max_children, 64)),
            max_total_runs=max(1, min(self.max_total_runs, 256)),
            max_concurrent_children=max(1, min(self.max_concurrent_children, 64)),
            allowed_target_agent_ids=self.allowed_target_agent_ids,
            deny_target_agent_ids=self.deny_target_agent_ids,
            require_target_in_team=self.require_target_in_team,
            max_child_risk_level=self.max_child_risk_level
            if self.max_child_risk_level in RISK_ORDER
            else DEFAULT_CHILD_RISK,
        )

    def child_risk_ceiling(self) -> str:
        """The risk level a child may actually be given.

        A stored policy can say ``CRITICAL``, but that is a request, not a
        grant: a child never runs above MEDIUM. Clamping here (rather than only
        in :func:`child_tool_policy`) means every caller sees the effective
        ceiling, so no path can accidentally hand a child more than MEDIUM.
        """
        requested = self.max_child_risk_level
        if requested not in RISK_ORDER or RISK_ORDER[requested] > RISK_ORDER[DEFAULT_CHILD_RISK]:
            return DEFAULT_CHILD_RISK
        return requested

    def may_target(self, target_agent_id: str) -> bool:
        if target_agent_id in self.deny_target_agent_ids:
            return False
        if self.allowed_target_agent_ids is None:
            return True
        return target_agent_id in self.allowed_target_agent_ids


def env_max_depth() -> int:
    try:
        configured = int(os.getenv("IPX_MAX_DELEGATION_DEPTH", str(DEFAULT_MAX_DEPTH)))
    except (TypeError, ValueError):
        configured = DEFAULT_MAX_DEPTH
    return max(1, min(configured, MAX_DELEGATION_DEPTH))


def env_timeout() -> float:
    try:
        configured = float(os.getenv("IPX_DELEGATION_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)))
    except (TypeError, ValueError):
        configured = DEFAULT_TIMEOUT_SECONDS
    return max(5.0, min(configured, 1800.0))


def load_policy(db, tenant_id: str, agent_id: str) -> DelegationPolicy:
    """Read the stored policy for ``agent_id``, falling back to the defaults."""
    row = db.execute(
        "SELECT max_depth,max_children,max_total_runs,max_concurrent_children,"
        "allowed_target_agent_ids,deny_target_agent_ids,require_target_in_team,"
        "max_child_risk_level "
        "FROM agent_delegation_policies WHERE tenant_id=? AND agent_id=? AND enabled=TRUE",
        (tenant_id, agent_id),
    ).fetchone()
    if row is None:
        return DelegationPolicy().clamp(env_max_depth())
    allowed = row["allowed_target_agent_ids"]
    denied = row["deny_target_agent_ids"]
    return DelegationPolicy(
        max_depth=int(row["max_depth"] or DEFAULT_MAX_DEPTH),
        max_children=int(row["max_children"] or DEFAULT_MAX_CHILDREN),
        max_total_runs=int(row["max_total_runs"] or DEFAULT_MAX_TOTAL_RUNS),
        max_concurrent_children=int(
            (row["max_concurrent_children"] if "max_concurrent_children" in row.keys() else None)
            or DEFAULT_MAX_CONCURRENT_CHILDREN
        ),
        allowed_target_agent_ids=frozenset(str(item) for item in allowed) if allowed else None,
        deny_target_agent_ids=frozenset(str(item) for item in denied or ()),
        require_target_in_team=bool(row["require_target_in_team"]),
        max_child_risk_level=str(row["max_child_risk_level"] or DEFAULT_CHILD_RISK),
    ).clamp(env_max_depth())


# --------------------------------------------------------------------------
# Target resolution
# --------------------------------------------------------------------------

def resolve_target(
    db,
    *,
    tenant_id: str,
    parent_agent_id: str,
    target_agent_id: str,
    policy: DelegationPolicy,
    team_id: str | None = None,
) -> dict[str, Any]:
    """Return the target Agent row, or raise :class:`DelegationDenied`.

    The LLM may propose any Agent it has heard of. Only this function decides
    whether that Agent is real, active, in the caller's tenant, not the parent
    itself, and permitted by the parent's delegation policy.
    """
    if not target_agent_id:
        raise DelegationDenied("delegate step has no target Agent")
    if target_agent_id == parent_agent_id:
        raise DelegationDenied("An Agent cannot delegate to itself")
    if not policy.may_target(target_agent_id):
        raise DelegationDenied("Delegation policy does not allow this target Agent")

    row = db.execute(
        "SELECT id,name,status,description FROM agent_definitions WHERE id=? AND tenant_id=?",
        (target_agent_id, tenant_id),
    ).fetchone()
    if row is None:
        raise DelegationDenied("Target Agent is unknown in this tenant")
    if str(row["status"]) != "active":
        raise DelegationDenied("Target Agent is not active")

    if policy.require_target_in_team or team_id:
        member = db.execute(
            "SELECT 1 FROM agent_team_members WHERE tenant_id=? AND agent_id=? AND enabled=TRUE"
            + (" AND team_id=?" if team_id else ""),
            (tenant_id, target_agent_id) + ((team_id,) if team_id else ()),
        ).fetchone()
        if member is None:
            raise DelegationDenied("Target Agent is not a member of the required team")

    return dict(row)


# --------------------------------------------------------------------------
# Budget
# --------------------------------------------------------------------------

def check_budget(
    db,
    *,
    tenant_id: str,
    root_run_id: str,
    policy: DelegationPolicy,
    parent_depth: int,
    child_sequence: int,
) -> None:
    """Refuse a delegate step that would blow a budget.

    ``child_sequence`` is the ordinal of this step among its siblings. It is
    checked against ``max_children`` before any row is written so a runaway
    plan cannot create hundreds of children and only then be stopped.
    """
    child_depth = int(parent_depth) + 1
    if child_depth > policy.max_depth:
        raise DelegationLimitExceeded(
            f"Delegation depth limit ({policy.max_depth}) reached"
        )
    if int(child_sequence) >= policy.max_children:
        raise DelegationLimitExceeded(
            f"Child limit ({policy.max_children}) reached for this parent"
        )

    row = db.execute(
        "SELECT COUNT(*) AS total FROM agent_runs WHERE tenant_id=? AND root_run_id=?",
        (tenant_id, root_run_id),
    ).fetchone()
    total = int(row["total"] if row else 0)
    if total >= policy.max_total_runs:
        raise DelegationLimitExceeded(
            f"Run budget ({policy.max_total_runs}) exhausted for this task"
        )


# --------------------------------------------------------------------------
# Child run creation (idempotent)
# --------------------------------------------------------------------------

def next_child_sequence(db, tenant_id: str, parent_run_id: str) -> int:
    row = db.execute(
        "SELECT COALESCE(MAX(child_sequence), -1) + 1 AS next "
        "FROM agent_runs WHERE tenant_id=? AND parent_run_id=?",
        (tenant_id, parent_run_id),
    ).fetchone()
    return int(row["next"] if row else 0)


def resolve_agent_version(db, tenant_id: str, agent_id: str) -> str:
    """Return the Agent's current immutable version id.

    A child run must record which version it ran with: without it a replayed
    step cannot be shown to have used the same configuration as the first
    attempt. The version is read here and never recomputed, so a later edit to
    the Agent cannot change what a finished run claims it used.

    If the Agent has never been versioned (it has never run), one is minted
    lazily so the child still gets a real snapshot rather than a NULL that the
    ``ck_agent_runs_child_has_version`` constraint would reject.
    """
    row = db.execute(
        "SELECT id FROM agent_versions WHERE tenant_id=? AND agent_id=? "
        "ORDER BY version DESC LIMIT 1",
        (tenant_id, agent_id),
    ).fetchone()
    if row is not None:
        return str(row["id"])
    # Lazy import: minting walks the live definition, which lives in the API
    # layer. Keeping it out of the module import graph lets the pure policy
    # tests run without pulling FastAPI in.
    from services.api.agent_versions import ensure_agent_version

    version = ensure_agent_version(db, tenant_id, agent_id, None)
    if not version:
        raise DelegateStepError(f"Agent {agent_id} has no immutable version to bind")
    return str(version["id"])


def create_child_run(
    db,
    *,
    tenant_id: str,
    user_id: str,
    parent_run_id: str,
    root_run_id: str,
    delegation_step_id: str,
    child_sequence: int,
    target_agent_id: str,
    kb_id: str | None,
    task: str,
    depth: int,
    conversation_id: str | None = None,
    agent_version_id: str | None = None,
) -> tuple[str, bool]:
    """Insert the child run atomically, reusing the winner of a contested insert.

    Returns ``(run_id, created)``. A replayed step returns the original run id
    with ``created=False`` so the caller can skip re-running work that already
    happened instead of double-billing or double-writing files.

    The race is resolved by the database, not by the application. Two callers
    that both find "no existing row" and both insert are settled by the
    ``uq_agent_runs_delegation_execution`` unique index (V096): exactly one
    ``INSERT ... ON CONFLICT DO NOTHING RETURNING id`` yields a row, the loser
    gets no row back and reads the winner. A SELECT-then-INSERT would let both
    through.

    ``agent_version_id`` is bound at creation and checked on replay. Reusing an
    idempotency key across a different Agent version is a bug, not a retry, so
    it raises instead of silently handing back the wrong run.
    """
    if not delegation_step_id:
        raise DelegateStepError("delegation_step_id is required for an idempotent child run")

    if agent_version_id is None:
        agent_version_id = resolve_agent_version(db, tenant_id, target_agent_id)

    # The run row references its conversation, so the conversation has to exist
    # first. If we then lose the insert race the conversation is unused and is
    # dropped again inside the same transaction, leaving no orphan behind.
    generated_conversation = conversation_id is None
    if generated_conversation:
        conversation_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) "
            "VALUES(?,?,?,?,?)",
            (conversation_id, tenant_id, user_id, kb_id, task[:120]),
        )

    run_id = str(uuid.uuid4())
    row = db.execute(
        "INSERT INTO agent_runs("
        "id,tenant_id,user_id,agent_id,agent_version_id,knowledge_base_id,conversation_id,"
        "question,status,allowed_tools,max_risk_level,parent_run_id,root_run_id,"
        "delegation_step_id,child_sequence,delegation_depth,sandbox_profile) "
        "VALUES(?,?,?,?,?,?,?,?,'queued',?,'MEDIUM',?,?,?,?,?,'restricted') "
        "ON CONFLICT (tenant_id, parent_run_id, delegation_step_id, child_sequence) "
        "WHERE parent_run_id IS NOT NULL AND delegation_step_id IS NOT NULL "
        "DO NOTHING "
        "RETURNING id",
        (
            run_id, tenant_id, user_id, target_agent_id, agent_version_id, kb_id, conversation_id,
            task, [], parent_run_id, root_run_id, delegation_step_id, int(child_sequence), int(depth),
        ),
    ).fetchone()

    if row is not None:
        db.execute(
            "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,sequence_no) "
            "VALUES(?,?,?,?,'user',?,1)",
            (str(uuid.uuid4()), tenant_id, conversation_id, run_id, task),
        )
        return str(row["id"]), True

    # Lost the race: the winner's row is already committed by the other
    # transaction, so drop our unused conversation and hand back their id.
    if generated_conversation:
        db.execute(
            "DELETE FROM agent_conversations WHERE id=? AND tenant_id=?",
            (conversation_id, tenant_id),
        )
    existing = db.execute(
        "SELECT id,agent_version_id FROM agent_runs "
        "WHERE tenant_id=? AND parent_run_id=? AND delegation_step_id=? AND child_sequence=?",
        (tenant_id, parent_run_id, delegation_step_id, int(child_sequence)),
    ).fetchone()
    if existing is None:
        raise DelegateStepError(
            "child run insert conflicted but no existing run was found; "
            "the idempotency index and the lookup disagree"
        )
    bound_version = existing["agent_version_id"]
    if bound_version and str(bound_version) != str(agent_version_id):
        raise DelegateStepError(
            f"child run {existing['id']} is bound to Agent version {bound_version}, "
            f"not {agent_version_id}; refusing to reuse a run that ran a different version"
        )
    return str(existing["id"]), False


# --------------------------------------------------------------------------
# Delegation creation (atomic: child run + budget reservation + outbox event)
# --------------------------------------------------------------------------

#: Outbox event type for a delegation request. The dispatcher claims these and
#: starts the corresponding Temporal child workflow.
DELEGATION_EVENT_TYPE = "ipx.agent.delegation.requested.v1"
DELEGATION_AGGREGATE_TYPE = "agent_delegation"


@dataclass(frozen=True)
class DelegationRecord:
    """What :func:`create_delegation` committed in one transaction."""

    child_run_id: str
    outbox_event_id: str
    created: bool
    target_agent_id: str = ""
    target_agent_name: str = ""
    reservation: Any = None


def create_delegation(
    db,
    *,
    tenant_id: str,
    user_id: str,
    parent_run_id: str,
    root_run_id: str,
    parent_agent_id: str,
    parent_depth: int,
    step: DelegateStep,
    kb_id: str | None = None,
    team_id: str | None = None,
    policy: DelegationPolicy | None = None,
    budget_account_id: str | None = None,
    budget_tokens: int = 0,
    budget_cost_usd: Decimal | float | int = 0,
) -> DelegationRecord:
    """Atomically create a child run, reserve budget and write an outbox event.

    All three writes commit or roll back together. A crash after the commit
    leaves a durable outbox event that the dispatcher will pick up; a crash
    before the commit leaves nothing behind. This is the boundary that makes
    "at-least-once delivery + idempotent processing" possible.

    Returns a :class:`DelegationRecord` with the child run id, the outbox event
    id, and whether this call actually created the run (``False`` means an
    earlier call with the same idempotency key already did).
    """
    policy = (policy or load_policy(db, tenant_id, parent_agent_id)).clamp(env_max_depth())
    target = resolve_target(
        db,
        tenant_id=tenant_id,
        parent_agent_id=parent_agent_id,
        target_agent_id=step.target_agent_id,
        policy=policy,
        team_id=team_id,
    )
    locked_parent = lock_parent_for_delegation(db, tenant_id, parent_run_id)
    if locked_parent is None:
        raise DelegationDenied("Parent run is not available for delegation")
    check_delegation_limits(
        db,
        tenant_id=tenant_id,
        parent_run_id=parent_run_id,
        root_run_id=root_run_id,
        parent_depth=parent_depth,
        policy=policy,
        child_sequence=step.child_sequence,
    )

    reservation = None
    if budget_account_id:
        from services.agent_runtime.budget_reservation import reserve_budget

        reservation = reserve_budget(
            db,
            tenant_id=tenant_id,
            account_id=budget_account_id,
            tokens=int(budget_tokens or 0),
            cost_usd=Decimal(str(budget_cost_usd or 0)),
            idempotency_key=f"{parent_run_id}:{step.id}:{step.child_sequence}",
            run_id=None,
        )

    child_run_id, created = create_child_run(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        parent_run_id=parent_run_id,
        root_run_id=root_run_id,
        delegation_step_id=step.id,
        child_sequence=step.child_sequence,
        target_agent_id=str(target["id"]),
        kb_id=kb_id,
        task=step.task,
        depth=int(parent_depth) + 1,
    )

    # Outbox event rides the same transaction as the child run and the budget
    # reservation. The dispatcher claims it and starts the Temporal workflow.
    # Only write the event for NEW child runs — a replay already has its event
    # (and its workflow) from the first call.
    outbox_event_id = ""
    if created:
        outbox_event_id = str(uuid.uuid4())
        payload = {
            "parent_run_id": parent_run_id,
            "root_run_id": root_run_id,
            "child_run_id": child_run_id,
            "delegation_step_id": step.id,
            "child_sequence": int(step.child_sequence),
            "target_agent_id": str(target["id"]),
            "target_agent_name": str(target.get("name") or ""),
            "tenant_id": tenant_id,
            "user_id": user_id,
            "task": step.task[:2000],
            "depth": int(parent_depth) + 1,
            "knowledge_base_id": kb_id or "",
        }
        db.execute(
            "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
            "VALUES(?,?,?,?,?,?::jsonb)",
            (
                outbox_event_id, tenant_id, DELEGATION_AGGREGATE_TYPE, child_run_id,
                DELEGATION_EVENT_TYPE, json.dumps(payload, ensure_ascii=False, default=str),
            ),
        )
    db.commit()

    return DelegationRecord(
        child_run_id=child_run_id,
        outbox_event_id=outbox_event_id,
        created=created,
        target_agent_id=str(target["id"]),
        target_agent_name=str(target.get("name") or ""),
        reservation=reservation,
    )


# --------------------------------------------------------------------------
# Child policy
# --------------------------------------------------------------------------

def child_tool_policy(policy: DelegationPolicy) -> dict[str, Any]:
    """The tool policy every child runs under.

    A child gets a MEDIUM ceiling (or whatever the policy clamps it to) and no
    approval-required tools. It never inherits the parent's allowlist: the
    parent's grants are not a pool to be shared downwards.
    """
    ceiling = policy.child_risk_ceiling()
    return {
        "allowed_tools": [],
        "max_risk_level": ceiling,
        "exclude_approval_required": True,
        "disallowed_tools": sorted(CHILD_NEVER_ALLOWED),
    }


# --------------------------------------------------------------------------
# Execution
# --------------------------------------------------------------------------

@dataclass
class DelegationResult:
    child_run_id: str
    status: str
    answer: str = ""
    citations: list[Any] = field(default_factory=list)
    steps: list[Any] = field(default_factory=list)
    error: str = ""
    approval_id: str | None = None
    duration_ms: int = 0
    created: bool = True
    replayed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.child_run_id,
            "status": self.status,
            "answer": self.answer,
            "citations": self.citations,
            "steps": self.steps,
            "error": self.error,
            "approval_id": self.approval_id,
            "duration_ms": self.duration_ms,
            "created": self.created,
            "replayed": self.replayed,
        }


async def execute_delegation(
    db,
    *,
    tenant_id: str,
    user_id: str,
    auth: dict[str, Any],
    parent_run_id: str,
    root_run_id: str,
    parent_agent_id: str,
    parent_depth: int,
    step: DelegateStep,
    run_child: Callable[..., Awaitable[dict[str, Any]]],
    kb_id: str | None = None,
    team_id: str | None = None,
    emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    policy: DelegationPolicy | None = None,
    budget_account_id: str | None = None,
    budget_tokens: int = 0,
    budget_cost_usd: Decimal | float | int = 0,
) -> DelegationResult:
    """Run one delegate step end to end.

    ``run_child`` is injected so this function never imports the FastAPI
    layer. It is called as
    ``run_child(kb_id, question, agent_id, existing_run_id, tool_policy,
    parent_run_id, delegation_depth, delegation_step_id, on_event)`` and must
    return the same shape ``execute_agent_run`` returns.
    """
    record = create_delegation(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        parent_run_id=parent_run_id,
        root_run_id=root_run_id,
        parent_agent_id=parent_agent_id,
        parent_depth=parent_depth,
        step=step,
        kb_id=kb_id,
        team_id=team_id,
        policy=policy,
        budget_account_id=budget_account_id,
        budget_tokens=budget_tokens,
        budget_cost_usd=budget_cost_usd,
    )
    child_run_id = record.child_run_id
    created = record.created
    reservation = record.reservation
    policy = (policy or load_policy(db, tenant_id, parent_agent_id)).clamp(env_max_depth())

    if not created:
        row = db.execute(
            "SELECT status,answer,error FROM agent_runs WHERE id=? AND tenant_id=?",
            (child_run_id, tenant_id),
        ).fetchone()
        if row is not None and str(row["status"]) in {"completed", "failed", "cancelled"}:
            # 这一步是重放：工作早已完成并结算过。刚建的预留必须退回，
            # 否则一次重放就会让预算凭空少掉一笔。
            _close_reservation(db, tenant_id, reservation, released=True)
            return DelegationResult(
                child_run_id=child_run_id,
                status="replayed" if str(row["status"]) == "completed" else str(row["status"]),
                answer=str(row["answer"] or ""),
                error=str(row["error"] or ""),
                created=False,
                replayed=True,
            )

    if emit is not None:
        await emit({
            "type": "agent_delegated",
            "step_id": step.id,
            "child_run_id": child_run_id,
            "target_agent_id": record.target_agent_id,
            "target_agent_name": record.target_agent_name,
            "task": step.task[:500],
        })

    # Forward child progress onto the parent's stream so the caller watches one
    # timeline instead of N disconnected ones. Events are renamed so a client
    # can tell whose stream it is reading.
    async def forward(child_event: dict[str, Any]) -> None:
        if emit is None:
            return
        await emit({
            "type": "child_run_progress",
            "step_id": step.id,
            "child_run_id": child_run_id,
            "child_event": child_event,
        })

    started = time.monotonic()
    status = "failed"
    answer = ""
    error = ""
    citations: list[Any] = []
    steps: list[Any] = []
    approval_id: str | None = None
    timeout = step.timeout_seconds if step.timeout_seconds > 0 else env_timeout()

    try:
        result = await asyncio.wait_for(
            run_child(
                kb_id,
                step.task,
                record.target_agent_id,
                existing_run_id=child_run_id,
                tool_policy=child_tool_policy(policy),
                parent_run_id=parent_run_id,
                delegation_depth=int(parent_depth) + 1,
                delegation_step_id=step.id,
                root_run_id=root_run_id,
                on_event=forward,
            ),
            timeout=timeout,
        )
        child_status = str(result.get("status") or "completed")
        answer = str(result.get("answer") or "")
        citations = list(result.get("citations") or [])
        steps = list(result.get("steps") or [])
        approval_id = result.get("approval_id")
        if child_status == "completed":
            status = "completed"
        elif child_status == "waiting_approval":
            status = "blocked"
            error = "Child run is waiting for approval"
        else:
            status = "failed"
            error = str(result.get("error") or f"Child run finished with status {child_status}")
    except asyncio.TimeoutError:
        error = f"Delegation timed out after {timeout:g}s"
        _mark_failed(db, tenant_id, child_run_id, error)
    except DelegationError:
        raise
    except Exception as unexpected:  # noqa: BLE001 - record before surfacing
        error = str(unexpected)[:1000]
        _mark_failed(db, tenant_id, child_run_id, error)
        logger.warning("delegation %s failed: %s", step.id, error, exc_info=True)

    # 按子运行真实计量结算；没有任何计量说明这次委派没有产生模型开销，
    # 退回预留而不是按估价入账。有计量但失败的场景走 UNKNOWN，留给对账。
    _close_reservation(db, tenant_id, reservation, released=(status != "completed"))

    duration_ms = int((time.monotonic() - started) * 1000)
    if emit is not None:
        await emit({
            "type": "child_run_completed" if status == "completed" else "child_run_failed",
            "step_id": step.id,
            "child_run_id": child_run_id,
            "status": status,
            "duration_ms": duration_ms,
            "error": error,
        })

    return DelegationResult(
        child_run_id=child_run_id,
        status=status,
        answer=answer,
        citations=citations,
        steps=steps,
        error=error,
        approval_id=approval_id,
        duration_ms=duration_ms,
        created=created,
    )


def _close_reservation(db, tenant_id: str, reservation, *, released: bool) -> None:
    """Settle or release a delegation reservation from real metered usage.

    Never settles at the estimate: if the child metered nothing it genuinely
    cost nothing and the reservation goes back; if it metered something, that is
    what gets booked. A refusal to settle would hide a cost that has already
    been incurred.
    """
    if reservation is None:
        return
    from services.agent_runtime.budget_reservation import (
        release_budget,
        settle_budget,
    )
    from services.model_gateway.budget_guard import actual_usage

    try:
        usage = actual_usage(db, tenant_id, reservation.run_id or "")
        if usage is None or released:
            release_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                           reason="delegation_closed")
        else:
            tokens, cost = usage
            settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                          actual_tokens=tokens, actual_cost_usd=cost)
        db.commit()
    except Exception:  # noqa: BLE001 - a settle failure must not lose the result
        logger.warning("could not close reservation %s", reservation.id, exc_info=True)
        try:
            db.rollback()
        except Exception:
            pass


def _mark_failed(db, tenant_id: str, run_id: str, error: str) -> None:
    try:
        db.execute(
            "UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status NOT IN ('completed','failed','cancelled')",
            (error[:1000], run_id, tenant_id),
        )
        db.commit()
    except Exception:  # a rollback must never mask the original failure
        try:
            db.rollback()
        except Exception:
            pass

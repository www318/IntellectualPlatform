"""Activity-level idempotency for Temporal activity retries.

When Temporal retries an activity after a worker crash, the activity must not
repeat side effects it already committed. This module provides the guard:

* :func:`begin_operation` — claim an operation key. Returns ``None`` if the
  operation already succeeded (skip the work); raises ``OperationConflict`` if
  the same key was used with different parameters.
* :func:`complete_operation` — mark success and store the result.
* :func:`fail_operation` — mark failure (or UNKNOWN if the outcome is uncertain).
* :func:`operation_context` — context manager that wraps the above.

The ``operation_key`` is deterministic (derived from the logical identity of
the work), and ``request_hash`` catches the dangerous case of the same key
being reused with *different* parameters — a bug, not a retry.

Unlike ``agent_tool_executions`` (which guards tool calls within a run), this
table guards *activity* calls across Temporal retries.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("ipx.activity_idempotency")

#: Operation states.
PENDING = "PENDING"
IN_PROGRESS = "IN_PROGRESS"
SUCCEEDED = "SUCCEEDED"
FAILED = "FAILED"
UNKNOWN = "UNKNOWN"

TERMINAL_STATES = frozenset({SUCCEEDED, FAILED})


class OperationConflict(RuntimeError):
    """The same operation key was reused with different parameters."""


class OperationStateError(RuntimeError):
    """The operation is in a state that does not allow this transition."""


def _lease_seconds() -> int:
    """How long an IN_PROGRESS claim is trusted before it can be reclaimed."""
    try:
        return max(60, int(os.getenv("IPX_ACTIVITY_LEASE_SECONDS", "900")))
    except ValueError:
        return 900


def _hash_request(params: Any) -> str:
    """Deterministic hash of the request parameters."""
    encoded = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class OperationResult:
    """What :func:`complete_operation` stored."""

    status: str
    result: dict[str, Any]
    error: str = ""


def begin_operation(
    db,
    *,
    tenant_id: str,
    operation_key: str,
    request_params: Any,
) -> OperationResult | None:
    """Claim an operation key for execution.

    Returns ``None`` if the operation already succeeded (the caller should skip
    the work and return the stored result). Returns an :class:`OperationResult`
    with ``status='IN_PROGRESS'`` if this call claimed the operation.

    Raises :class:`OperationConflict` if the same key was used with different
    parameters. Raises :class:`OperationStateError` if the operation is
    currently IN_PROGRESS (another worker is executing it).
    """
    request_hash = _hash_request(request_params)

    # Try to insert a new row.
    row = db.execute(
        "INSERT INTO agent_activity_operations("
        "id,tenant_id,operation_key,request_hash,status,attempt_count) "
        "VALUES(?,?,?,?,?,1) "
        "ON CONFLICT (tenant_id, operation_key) DO NOTHING "
        "RETURNING id",
        (str(uuid.uuid4()), tenant_id, operation_key, request_hash, IN_PROGRESS),
    ).fetchone()

    if row is not None:
        # We claimed it.
        return OperationResult(status=IN_PROGRESS, result={})

    # Row already exists — check what state it's in.
    existing = db.execute(
        "SELECT status,request_hash,result_json,error FROM agent_activity_operations "
        "WHERE tenant_id=? AND operation_key=?",
        (tenant_id, operation_key),
    ).fetchone()

    if existing is None:
        raise OperationStateError(
            f"operation {operation_key} insert conflicted but no row found"
        )

    stored_hash = str(existing["request_hash"] or "")
    if stored_hash and stored_hash != request_hash:
        raise OperationConflict(
            f"operation key {operation_key!r} was reused with different parameters"
        )

    status = str(existing["status"] or "")
    if status == SUCCEEDED:
        result_raw = existing["result_json"]
        result = json.loads(result_raw) if isinstance(result_raw, str) else (result_raw or {})
        return OperationResult(status=SUCCEEDED, result=result if isinstance(result, dict) else {})

    # Atomic claim: the WHERE clause carries the state we just observed so two
    # concurrent retries can never both claim the same operation. An IN_PROGRESS
    # row is only reclaimable once its lease (anchored on updated_at) expires.
    if status == IN_PROGRESS:
        claim = db.execute(
            "UPDATE agent_activity_operations "
            "SET status=?, attempt_count=attempt_count+1, updated_at=now() "
            "WHERE tenant_id=? AND operation_key=? AND status=? "
            "AND updated_at < now() - (? * interval '1 second')",
            (IN_PROGRESS, tenant_id, operation_key, IN_PROGRESS, _lease_seconds()),
        )
    elif status in (PENDING, FAILED, UNKNOWN):
        claim = db.execute(
            "UPDATE agent_activity_operations "
            "SET status=?, attempt_count=attempt_count+1, updated_at=now() "
            "WHERE tenant_id=? AND operation_key=? AND status=?",
            (IN_PROGRESS, tenant_id, operation_key, status),
        )
    else:
        raise OperationStateError(
            f"operation {operation_key!r} has unexpected status {status!r}"
        )

    if getattr(claim, "rowcount", 0) != 1:
        raise OperationStateError(
            f"operation {operation_key!r} was claimed concurrently or its lease is still active"
        )
    return OperationResult(status=IN_PROGRESS, result={})


def complete_operation(
    db,
    *,
    tenant_id: str,
    operation_key: str,
    result: dict[str, Any],
) -> None:
    """Mark an operation as succeeded and store its result."""
    db.execute(
        "UPDATE agent_activity_operations "
        "SET status=?, result_json=?::jsonb, error='', updated_at=now() "
        "WHERE tenant_id=? AND operation_key=?",
        (SUCCEEDED, json.dumps(result, ensure_ascii=False, default=str), tenant_id, operation_key),
    )


def fail_operation(
    db,
    *,
    tenant_id: str,
    operation_key: str,
    error: str,
    uncertain: bool = False,
) -> None:
    """Mark an operation as failed (or UNKNOWN if the outcome is uncertain).

    ``uncertain=True`` means the side effect may or may not have happened
    (e.g., a timeout after sending a request). The operation is marked UNKNOWN
    and left for reconciliation rather than being retried blindly.
    """
    status = UNKNOWN if uncertain else FAILED
    db.execute(
        "UPDATE agent_activity_operations "
        "SET status=?, error=?, updated_at=now() "
        "WHERE tenant_id=? AND operation_key=?",
        (status, error[:1000], tenant_id, operation_key),
    )


@contextmanager
def operation_context(
    db,
    *,
    tenant_id: str,
    operation_key: str,
    request_params: Any,
):
    """Context manager wrapping begin/complete/fail.

    Usage::

        with operation_context(db, tenant_id=tid, operation_key=key, request_params=params) as op:
            if op.status == SUCCEEDED:
                return op.result
            result = do_work()
            op.store(result)
            return result

    If the block raises, the operation is marked FAILED (or UNKNOWN for
    ``TransientToolError`` with reason ``uncertain``).
    """
    outcome = begin_operation(
        db, tenant_id=tenant_id, operation_key=operation_key, request_params=request_params,
    )
    if outcome is not None and outcome.status == SUCCEEDED:
        yield outcome
        return

    op = _ActiveOperation(db, tenant_id=tenant_id, operation_key=operation_key)
    try:
        yield op
    except Exception as error:
        uncertain = getattr(error, "reason", "") == "uncertain"
        fail_operation(
            db, tenant_id=tenant_id, operation_key=operation_key,
            error=str(error), uncertain=uncertain,
        )
        raise
    else:
        if op._stored_result is not None:
            complete_operation(
                db, tenant_id=tenant_id, operation_key=operation_key,
                result=op._stored_result,
            )
        else:
            complete_operation(
                db, tenant_id=tenant_id, operation_key=operation_key, result={},
            )


class _ActiveOperation:
    """Internal helper for :func:`operation_context`."""

    def __init__(self, db, *, tenant_id: str, operation_key: str) -> None:
        self._db = db
        self._tenant_id = tenant_id
        self._operation_key = operation_key
        self._stored_result: dict[str, Any] | None = None

    @property
    def status(self) -> str:
        return IN_PROGRESS

    def store(self, result: dict[str, Any]) -> None:
        self._stored_result = result

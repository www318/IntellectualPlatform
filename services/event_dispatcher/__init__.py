"""Temporal workflow dispatcher for delegation outbox events.

Claims ``outbox_events`` rows with ``aggregate_type='agent_delegation'`` and
starts the corresponding Temporal child workflows. Uses the same lease /
exponential-backoff / dead-letter pattern as ``services/outbox_relay`` so
several dispatcher replicas never process the same event concurrently.

Determinism: the Temporal workflow id is derived from
``(parent_run_id, delegation_step_id, child_sequence)`` — exactly the same key
the child run row is idempotent on. Starting the same event twice is therefore
a no-op: Temporal either returns the running workflow or the finished result.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("ipx.event_dispatcher")

#: Event type written by ``create_delegation()``.
DELEGATION_EVENT_TYPE = "ipx.agent.delegation.requested.v1"
DELEGATION_AGGREGATE_TYPE = "agent_delegation"


@dataclass(frozen=True)
class DelegationEvent:
    """One undelivered delegation outbox row."""

    id: str
    tenant_id: str
    aggregate_type: str
    aggregate_id: str
    event_type: str
    payload: dict[str, Any]
    occurred_at: str = ""
    attempts: int = 0


def _row_value(row, key: str, index: int | None = None):
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        if index is not None:
            try:
                return row[index]
            except (KeyError, IndexError, TypeError):
                return None
        return None


def _as_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {"raw": value}
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    return {}


def _event_from_row(row) -> DelegationEvent:
    return DelegationEvent(
        id=str(_row_value(row, "event_id", 0)),
        tenant_id=str(_row_value(row, "tenant_id", 1)),
        aggregate_type=str(_row_value(row, "aggregate_type", 2) or ""),
        aggregate_id=str(_row_value(row, "aggregate_id", 3) or ""),
        event_type=str(_row_value(row, "event_type", 4) or ""),
        payload=_as_mapping(_row_value(row, "payload", 5)),
        occurred_at=str(_row_value(row, "occurred_at", 6) or ""),
        attempts=int(_row_value(row, "attempts", 7) or 0),
    )


def claim_events(conn, batch_size: int = 10, lease_seconds: int = 60) -> list[DelegationEvent]:
    """Lease up to ``batch_size`` pending delegation events."""
    rows = conn.execute(
        "SELECT * FROM ipx_delegation_outbox_claim(?,?)",
        (batch_size, lease_seconds),
    ).fetchall()
    return [_event_from_row(row) for row in rows]


def mark_published(conn, event_id: str) -> None:
    conn.execute("SELECT ipx_outbox_mark_published(?)", (event_id,))
    conn.commit()


def mark_failed(conn, event_id: str, error: str, retry_after_seconds: int | None) -> None:
    conn.execute(
        "SELECT ipx_outbox_mark_failed(?,?,?)",
        (event_id, error[:1000], retry_after_seconds),
    )
    conn.commit()


def backoff_seconds(attempts: int) -> int:
    """Exponential backoff capped at five minutes."""
    return min(2 ** max(attempts, 1) * 2, 300)


async def start_child_workflow(temporal_client, event: DelegationEvent) -> str:
    """Start the ``ChildAgentWorkflow`` for one delegation event.

    The workflow id is deterministic:
    ``agent-child-{parent_run_id}-{delegation_step_id}-{child_sequence}``.
    If a workflow with that id already exists (the event was delivered before),
    Temporal raises ``WorkflowAlreadyStartedError`` which is treated as success.
    """
    from temporalio.exceptions import WorkflowAlreadyStartedError

    from services.approval_workflow.child_agent_workflow import (
        ChildAgentRequest,
        ChildAgentWorkflow,
        child_workflow_id,
    )

    payload = event.payload
    parent_run_id = str(payload.get("parent_run_id") or "")
    delegation_step_id = str(payload.get("delegation_step_id") or "")
    child_sequence = int(payload.get("child_sequence") or 0)
    child_run_id = str(payload.get("child_run_id") or "")

    if not parent_run_id or not delegation_step_id or not child_run_id:
        raise ValueError(
            f"delegation event {event.id} is missing required fields: "
            f"parent_run_id={parent_run_id!r} delegation_step_id={delegation_step_id!r} "
            f"child_run_id={child_run_id!r}"
        )

    workflow_id = child_workflow_id(parent_run_id, delegation_step_id, child_sequence)
    request = ChildAgentRequest(
        tenant_id=str(payload.get("tenant_id") or event.tenant_id),
        user_id=str(payload.get("user_id") or ""),
        run_id=child_run_id,
        knowledge_base_id=payload.get("knowledge_base_id") or None,
        parent_run_id=parent_run_id,
        root_run_id=payload.get("root_run_id") or None,
        delegation_step_id=delegation_step_id,
        delegation_depth=int(payload.get("depth") or 0),
    )

    task_queue = os.getenv("IPX_AGENT_TASK_QUEUE", "ipx-agent-runs")
    try:
        await temporal_client.start_workflow(
            ChildAgentWorkflow.run,
            request,
            id=workflow_id,
            task_queue=task_queue,
        )
    except WorkflowAlreadyStartedError:
        logger.info("child workflow already started id=%s event=%s", workflow_id, event.id)
    return workflow_id


async def dispatch_once(
    conn,
    temporal_client,
    *,
    batch_size: int = 10,
    lease_seconds: int = 60,
    max_attempts: int = 10,
) -> dict[str, int]:
    """Claim, start workflows, mark published/failed. Returns counters."""
    delivered = failed = dead_lettered = 0
    for event in claim_events(conn, batch_size, lease_seconds):
        try:
            workflow_id = await start_child_workflow(temporal_client, event)
            mark_published(conn, event.id)
            delivered += 1
            logger.info(
                "delegation workflow started event=%s workflow=%s child_run=%s",
                event.id, workflow_id, event.aggregate_id,
            )
        except Exception as error:
            attempts = event.attempts + 1
            exhausted = attempts >= max_attempts
            mark_failed(
                conn, event.id, str(error),
                None if exhausted else backoff_seconds(attempts),
            )
            failed += 1
            if exhausted:
                dead_lettered += 1
                logger.error(
                    "delegation event dead-lettered id=%s attempts=%d error=%s",
                    event.id, attempts, error,
                )
            else:
                logger.warning(
                    "delegation dispatch failed id=%s attempts=%d error=%s",
                    event.id, attempts, error,
                )
    return {"delivered": delivered, "failed": failed, "dead_lettered": dead_lettered}


def enabled() -> bool:
    return os.getenv("IPX_EVENT_DISPATCHER_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}


async def main() -> None:
    """Run the dispatcher loop until interrupted."""
    import asyncio

    from services.api.database import connect, initialize

    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    initialize()

    address = os.getenv("IPX_TEMPORAL_ADDRESS", "").strip()
    if not address:
        raise RuntimeError("IPX_EVENT_DISPATCHER_ENABLED requires IPX_TEMPORAL_ADDRESS")
    from temporalio.client import Client

    temporal_client = None
    for attempt in range(60):
        try:
            temporal_client = await Client.connect(address)
            break
        except Exception:
            logger.warning("Temporal is not ready; dispatcher retry %d/60", attempt + 1)
            await asyncio.sleep(2)
    if temporal_client is None:
        raise RuntimeError("Temporal did not become ready within two minutes")

    interval = float(os.getenv("IPX_EVENT_DISPATCHER_POLL_INTERVAL_SECONDS", "2"))
    batch_size = int(os.getenv("IPX_EVENT_DISPATCHER_BATCH_SIZE", "10"))
    lease_seconds = int(os.getenv("IPX_EVENT_DISPATCHER_LEASE_SECONDS", "60"))
    max_attempts = int(os.getenv("IPX_EVENT_DISPATCHER_MAX_ATTEMPTS", "10"))

    logger.info(
        "event dispatcher started interval=%.1fs batch=%d lease=%ds",
        interval, batch_size, lease_seconds,
    )
    while True:
        connection = connect()
        try:
            counters = await dispatch_once(
                connection, temporal_client,
                batch_size=batch_size,
                lease_seconds=lease_seconds,
                max_attempts=max_attempts,
            )
            if any(counters.values()):
                logger.info("event dispatcher round %s", counters)
        except Exception:
            logger.exception("event dispatcher round failed")
            await asyncio.sleep(3)
        finally:
            connection.close()
        await asyncio.sleep(interval)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())

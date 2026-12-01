"""Run checkpoints and at-most-one dispatch for each Agent tool call.

An interrupted STARTED call is intentionally UNCERTAIN. The platform cannot
know whether a remote side effect happened before the connection disappeared.
An operator or a remote service with its own idempotency ledger must reconcile
it; automatically calling the tool again would be unsafe.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any

from services.agent_runtime.orchestrator import PlanStep, StepExecutor, TransientToolError

#: Argument names that must never be copied into the ledger.
_SENSITIVE_ARGUMENT = re.compile(
    r"(token|secret|password|passwd|api[_-]?key|authorization|credential|cookie)", re.IGNORECASE
)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def argument_snapshot(arguments: dict[str, Any], limit: int = 512) -> dict[str, str]:
    """A bounded snapshot of the arguments a tool call was made with.

    The ledger exists so an operator can reconcile an uncertain call; a hash
    alone shows nothing. Values are canonicalised and cut at ``limit``
    characters, and credential-shaped argument names are redacted rather than
    copied into the database.
    """
    snapshot: dict[str, str] = {}
    for name, value in arguments.items():
        if _SENSITIVE_ARGUMENT.search(str(name)):
            snapshot[str(name)] = "[redacted]"
            continue
        text = canonical_json(value)
        snapshot[str(name)] = text if len(text) <= limit else f"{text[:limit]}…"
    return snapshot


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def idempotency_key(tenant_id: str, run_id: str, tool_call_id: str) -> str:
    return digest([tenant_id, run_id, tool_call_id])


def load_checkpoint(db, tenant_id: str, run_id: str, key: str) -> dict | None:
    row = db.execute(
        "SELECT state_json FROM agent_run_checkpoints WHERE tenant_id=? AND run_id=? AND checkpoint_key=?",
        (tenant_id, run_id, key),
    ).fetchone()
    return json.loads(row["state_json"]) if row else None


def save_checkpoint(db, tenant_id: str, run_id: str, key: str, kind: str, state: dict) -> None:
    encoded = canonical_json(state)
    db.execute(
        "INSERT INTO agent_run_checkpoints(tenant_id,run_id,checkpoint_key,checkpoint_type,state_json) "
        "VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,run_id,checkpoint_key) DO NOTHING",
        (tenant_id, run_id, key, kind, encoded),
    )
    existing = load_checkpoint(db, tenant_id, run_id, key)
    if existing != state:
        db.rollback()
        raise RuntimeError(f"Checkpoint {key} already contains different state")
    db.commit()


def durable_executor(db, tenant_id: str, run_id: str, delegate: StepExecutor) -> StepExecutor:
    async def execute(step: PlanStep, arguments: dict[str, Any]) -> Any:
        call_id = step.step_id
        key = idempotency_key(tenant_id, run_id, call_id)
        args_hash = digest(arguments)
        inserted = db.execute(
            "INSERT INTO agent_tool_executions"
            "(id,tenant_id,run_id,idempotency_key,tool_call_id,tool_name,arguments_sha256,"
            "arguments_json,status) "
            "VALUES(?,?,?,?,?,?,?,?,'STARTED') ON CONFLICT DO NOTHING",
            (
                str(uuid.uuid4()), tenant_id, run_id, key, call_id, step.tool, args_hash,
                argument_snapshot(arguments),
            ),
        ).rowcount
        db.commit()  # The claim must survive a crash before any external call.
        row = db.execute(
            "SELECT status,tool_name,arguments_sha256,result_json FROM agent_tool_executions "
            "WHERE tenant_id=? AND idempotency_key=?",
            (tenant_id, key),
        ).fetchone()
        if row["tool_name"] != step.tool or row["arguments_sha256"] != args_hash:
            raise TransientToolError("Tool call identity was reused with different arguments", "uncertain")
        if not inserted:
            if row["status"] == "SUCCEEDED":
                return json.loads(row["result_json"])
            raise TransientToolError("Prior tool call has an uncertain outcome; manual reconciliation required", "uncertain")
        try:
            result = await delegate(step, arguments)
        except TransientToolError as error:
            if error.reason in {"approval_required", "plugin_denied", "question_required"}:
                # The policy, a plugin gate or the question gate stopped the
                # call before anything left the process, so the outcome is
                # known: no side effect happened. Release the claim instead of
                # marking it UNCERTAIN, otherwise a resumed run would be
                # refused forever.
                db.execute(
                    "DELETE FROM agent_tool_executions WHERE tenant_id=? AND idempotency_key=? AND status='STARTED'",
                    (tenant_id, key),
                )
                db.commit()
                raise
            db.execute(
                "UPDATE agent_tool_executions SET status='UNCERTAIN',error=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE tenant_id=? AND idempotency_key=? AND status='STARTED'",
                (str(error)[:1000], tenant_id, key),
            )
            db.commit()
            raise TransientToolError("Tool outcome is uncertain; manual reconciliation required", "uncertain") from error
        except BaseException as error:
            if step.tool == "ask_user":
                # This is an in-process pause, never an external side effect.
                # Any unexpected exception is safe to retry and must not strand
                # the whole run behind a manual-reconciliation lock.
                db.execute(
                    "DELETE FROM agent_tool_executions WHERE tenant_id=? AND idempotency_key=? AND status='STARTED'",
                    (tenant_id, key),
                )
                db.commit()
                raise
            db.execute(
                "UPDATE agent_tool_executions SET status='UNCERTAIN',error=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE tenant_id=? AND idempotency_key=? AND status='STARTED'",
                (str(error)[:1000], tenant_id, key),
            )
            db.commit()
            raise TransientToolError("Tool outcome is uncertain; manual reconciliation required", "uncertain") from error
        db.execute(
            "UPDATE agent_tool_executions SET status='SUCCEEDED',result_json=?,updated_at=CURRENT_TIMESTAMP "
            "WHERE tenant_id=? AND idempotency_key=? AND status='STARTED'",
            (canonical_json(result), tenant_id, key),
        )
        db.commit()
        return result

    return execute

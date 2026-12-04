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

REPLAY_SAFE_TOOLS = frozenset({
    "web_fetch", "web_search", "knowledge_search", "compare_versions",
    "web_browser_fetch", "web_browser_extract",
    "workspace_read", "workspace_list", "local_read_file", "local_list_dir",
    "local_search_files",
})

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


def _attempt_number(db, tenant_id: str, run_id: str, step_id: str) -> int:
    """How many times this step has already been dispatched.

    The counter cannot live on the claim row: a replay-safe call releases its
    claim when it fails, so ``agent_tool_executions.attempt_count`` would restart
    at 1 on every retry. Keeping it in the checkpoint table makes the ledger
    readable both live and after a crash.
    """
    row = db.execute(
        "SELECT state_json FROM agent_run_checkpoints "
        "WHERE tenant_id=? AND run_id=? AND checkpoint_key=?",
        (tenant_id, run_id, f"attempt_count:{step_id}"),
    ).fetchone()
    if not row:
        return 0
    try:
        return max(0, int(json.loads(row["state_json"]).get("count") or 0))
    except (TypeError, ValueError, AttributeError):
        return 0


def _store_attempt(db, tenant_id: str, run_id: str, step_id: str, attempt: int) -> None:
    db.execute(
        "INSERT INTO agent_run_checkpoints"
        "(tenant_id,run_id,checkpoint_key,checkpoint_type,state_json) "
        "VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,run_id,checkpoint_key) "
        "DO UPDATE SET state_json=excluded.state_json,updated_at=CURRENT_TIMESTAMP",
        (tenant_id, run_id, f"attempt_count:{step_id}", "ATTEMPTS",
         canonical_json({"count": attempt})),
    )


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


def load_resumed_results(db, tenant_id: str, run_id: str) -> dict[str, Any]:
    """Results of the calls this run already completed, keyed by step id.

    A resumed run must not call a tool twice. The ledger is the source of truth
    across run segments: a step that succeeded before the pause (or that the
    approval path executed) is replayed from here instead of being dispatched
    again — which would ask for a second approval on the same step.
    """
    rows = db.execute(
        "SELECT tool_call_id,result_json FROM agent_tool_executions "
        "WHERE tenant_id=? AND run_id=? AND status='SUCCEEDED'",
        (tenant_id, run_id),
    ).fetchall()
    results: dict[str, Any] = {}
    for row in rows:
        if not row["tool_call_id"]:
            continue
        try:
            results[str(row["tool_call_id"])] = json.loads(row["result_json"] or "null")
        except (TypeError, ValueError):
            continue
    return results


def uncertain_calls(db, tenant_id: str, run_id: str) -> int:
    """Calls whose outcome is unknown; a resumed run must not continue past them."""
    row = db.execute(
        "SELECT count(*) AS n FROM agent_tool_executions "
        "WHERE tenant_id=? AND run_id=? AND status IN ('STARTED','UNCERTAIN')",
        (tenant_id, run_id),
    ).fetchone()
    return int(row["n"]) if row else 0


def record_completed_call(
    db,
    tenant_id: str,
    run_id: str,
    step_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    result: Any,
) -> None:
    """Record a call the approval path executed, under the same step identity.

    The executor released its ``STARTED`` claim when it paused for approval, so
    without this write a resumed run would treat the step as never executed and
    open a second approval for the same call.
    """
    key = idempotency_key(tenant_id, run_id, step_id)
    args_hash = digest(arguments)
    encoded = canonical_json(result)
    db.execute(
        "INSERT INTO agent_tool_executions"
        "(id,tenant_id,run_id,idempotency_key,tool_call_id,tool_name,arguments_sha256,"
        "arguments_json,status,result_json) "
        "VALUES(?,?,?,?,?,?,?,?,'SUCCEEDED',?) ON CONFLICT DO NOTHING",
        (str(uuid.uuid4()), tenant_id, run_id, key, step_id, tool_name, args_hash,
         argument_snapshot(arguments), encoded),
    )
    # A claim left behind by a crashed segment is completed by the approval
    # path; an existing SUCCEEDED row is left untouched.
    db.execute(
        "UPDATE agent_tool_executions SET status='SUCCEEDED',result_json=?,updated_at=CURRENT_TIMESTAMP "
        "WHERE tenant_id=? AND idempotency_key=? AND status='STARTED'",
        (encoded, tenant_id, key),
    )


def durable_executor(db, tenant_id: str, run_id: str, delegate: StepExecutor) -> StepExecutor:
    async def execute(step: PlanStep, arguments: dict[str, Any]) -> Any:
        call_id = step.step_id
        key = idempotency_key(tenant_id, run_id, call_id)
        args_hash = digest(arguments)
        # 补丁的幂等键只取补丁参数本身（不含编排器注入的 __schema__），
        # 这样同一份被拒绝的 patch 不会因为步骤序号变化而重复消耗模型轮次。
        patch_digest = digest({
            name: value for name, value in arguments.items() if not name.startswith("__")
        })
        if step.tool == "local_apply_patch":
            rejected = load_checkpoint(
                db, tenant_id, run_id, f"patch_rejected:{patch_digest}",
            )
            if rejected:
                raise TransientToolError(
                    str(rejected.get("error") or "patch was rejected; read the file before retrying"),
                    "tool_rejected",
                )
        attempt = _attempt_number(db, tenant_id, run_id, call_id) + 1
        inserted = db.execute(
            "INSERT INTO agent_tool_executions"
            "(id,tenant_id,run_id,idempotency_key,tool_call_id,tool_name,arguments_sha256,"
            "arguments_json,attempt_count,status) "
            "VALUES(?,?,?,?,?,?,?,?,?,'STARTED') ON CONFLICT DO NOTHING",
            (
                str(uuid.uuid4()), tenant_id, run_id, key, call_id, step.tool, args_hash,
                argument_snapshot(arguments), attempt,
            ),
        ).rowcount
        if inserted:
            _store_attempt(db, tenant_id, run_id, call_id, attempt)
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
            # The delegate may have encountered a PostgreSQL statement failure.
            # Its connection is scoped to this step, so discard only this
            # step's uncommitted work before updating the durable ledger.
            db.rollback()
            if step.tool in REPLAY_SAFE_TOOLS:
                # These calls only observe data. A lost response cannot leave a
                # remote side effect behind, so retry/reconciliation is safe.
                db.execute(
                    "DELETE FROM agent_tool_executions WHERE tenant_id=? AND idempotency_key=? AND status='STARTED'",
                    (tenant_id, key),
                )
                db.commit()
                raise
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
            if error.reason == "tool_rejected":
                # 匹配失败没有产生写入：把 (run, patch_digest) 记为 REJECTED，
                # 同一份 patch 再次提交时直接短路，不再真正下发到设备。
                save_checkpoint(
                    db, tenant_id, run_id, f"patch_rejected:{patch_digest}",
                    "REJECTED", {"error": str(error)[:1000]},
                )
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
            # As above, never issue ledger SQL while the transaction is aborted.
            db.rollback()
            if step.tool in REPLAY_SAFE_TOOLS:
                db.execute(
                    "DELETE FROM agent_tool_executions WHERE tenant_id=? AND idempotency_key=? AND status='STARTED'",
                    (tenant_id, key),
                )
                db.commit()
                raise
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

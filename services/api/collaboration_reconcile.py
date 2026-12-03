"""UNCERTAIN 执行的安全对账（docs/specs/ipx-collaboration-durable-worker）。

Worker 不会自动重跑已有子运行的任务。管理员在这里读取 Agent 子运行，
核实租户与 Agent 关联后，把「已完成 / 已失败」的结论原子地写回执行记录与
协作快照；仍在运行或无法确认时只记录检查与备注，继续保持 UNCERTAIN。
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from services.api import collaboration_executions as queue, collaboration_store
from services.api.audit_log import record_event
from services.api.collaboration_store import CollaborationConflict, CollaborationNotFound

_SUCCESS = {"completed"}
_FAILURE = {"failed", "cancelled"}
_ACTIONS = {"recheck", "accept", "mark_failed", "defer"}


def child_run(db, tenant_id: str, child_run_id: str | None) -> dict[str, Any] | None:
    if not child_run_id:
        return None
    row = db.execute(
        "SELECT id,agent_id,status,answer,error,updated_at "
        "FROM agent_runs WHERE id=? AND tenant_id=?",
        (child_run_id, tenant_id),
    ).fetchone()
    if row is None:
        return None
    updated = row["updated_at"]
    return {
        "id": str(row["id"]),
        "agent_id": str(row["agent_id"]) if row["agent_id"] else None,
        "status": row["status"],
        "answer": row["answer"] or "",
        "error": row["error"] or "",
        "updated_at": updated.isoformat() if hasattr(updated, "isoformat") else updated,
    }


def recommendation(child: dict[str, Any] | None) -> str:
    if child is None:
        return "missing"
    if child["status"] in _SUCCESS:
        return "completed"
    if child["status"] in _FAILURE:
        return "failed"
    return "running"


def reconcile(db, *, tenant_id: str, actor: str | None, run_id: str, task_id: str,
              execution_id: str, action: str, note: str, expected_version: int) -> dict[str, Any]:
    if action not in _ACTIONS:
        raise HTTPException(422, f"unknown reconciliation action: {action}")

    execution = queue.get(db, execution_id, tenant_id)
    if execution is None or execution["run_id"] != run_id or execution["task_id"] != task_id:
        raise HTTPException(404, "execution not found")
    if execution["status"] != queue.UNCERTAIN:
        raise HTTPException(409, "execution is not waiting for reconciliation")

    try:
        run, version = collaboration_store.load_run(db, tenant_id, run_id)
    except CollaborationNotFound as error:
        raise HTTPException(404, str(error)) from error
    task = run.tasks.get(task_id)
    if task is None:
        raise HTTPException(404, "collaboration task not found")

    child = child_run(db, tenant_id, execution.get("child_run_id"))
    if child is not None and str(child.get("agent_id") or "") != str(task.assignee or ""):
        raise HTTPException(409, "child run does not belong to the assigned agent")
    state = recommendation(child)

    if action == "recheck":
        _touch(db, execution_id, tenant_id, expected_version, note, actor)
        db.commit()
        return _result(db, tenant_id, run_id, execution_id, child, state, run)

    if action == "defer":
        if not note.strip():
            raise HTTPException(422, "defer requires a note")
        _touch(db, execution_id, tenant_id, expected_version, note, actor)
        db.commit()
        return _result(db, tenant_id, run_id, execution_id, child, state, run)

    if task.status != "RUNNING":
        raise HTTPException(409, "collaboration task is not running")

    try:
        if action == "accept":
            if state != "completed":
                raise HTTPException(409, f"child run is not completed ({state})")
            payload = {"run_id": child["id"], "answer": child["answer"]}
            if not queue.resolve(db, execution_id, tenant_id, expected_version=expected_version,
                                 status=queue.SUCCEEDED, result=payload, error="",
                                 note=note, actor=actor):
                raise _stale()
            run.complete(task_id, payload)
            queue.advance_ready(db, tenant_id, run, execution.get("requested_by"))
            action_name = "collaboration.reconcile.accept"
        else:  # mark_failed
            if state != "failed":
                raise HTTPException(409, f"child run is not failed ({state})")
            message = child["error"] or f"Agent run {child['status']}"
            if not queue.resolve(db, execution_id, tenant_id, expected_version=expected_version,
                                 status=queue.FAILED, result=None, error=message,
                                 note=note, actor=actor):
                raise _stale()
            run.fail(task_id, message)
            action_name = "collaboration.reconcile.mark_failed"

        collaboration_store.save_run(db, run, expected_version=version)
        record_event(
            db, tenant_id=tenant_id, user_id=actor, action=action_name,
            resource_type="collaboration_run", resource_id=run_id,
            details={
                "execution_id": execution_id,
                "task_id": task_id,
                "child_run_id": execution.get("child_run_id"),
                "child_status": child["status"] if child else "missing",
                "old_state": queue.UNCERTAIN,
                "note": note,
            },
        )
        db.commit()
    except CollaborationConflict:
        db.rollback()
        raise HTTPException(409, "collaboration run changed concurrently; reload and retry") from None

    return _result(db, tenant_id, run_id, execution_id, child, state, run)


def _touch(db, execution_id: str, tenant_id: str, expected_version: int,
           note: str, actor: str | None) -> None:
    if not queue.touch_check(db, execution_id, tenant_id, expected_version=expected_version,
                             note=note, actor=actor):
        db.rollback()
        raise _stale()


def _stale() -> HTTPException:
    return HTTPException(409, "stale reconciliation; reload the execution and retry")


def _result(db, tenant_id: str, run_id: str, execution_id: str,
            child: dict[str, Any] | None, state: str, run) -> dict[str, Any]:
    return {
        "execution": queue.get(db, execution_id, tenant_id),
        "child": child,
        "recommendation": state,
        "run_status": run.status.value,
    }

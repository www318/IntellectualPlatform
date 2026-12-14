"""Shared device-worktree context for approved tool execution."""
from __future__ import annotations


def approved_device_context(db, row) -> dict | None:
    """The worktree authorization a parked device call must execute under.

    An approval resumes a call that was planned as part of a scoped run.  The
    normal executor passes the resolved worktree so the device writes into the
    bound worktree instead of its default workspace; both approval dispatch
    paths have to carry the same, freshly verified context.  Runs without a
    worktree intentionally keep the old behaviour.
    """
    run_id = row["run_id"]
    if not run_id:
        return None
    run = db.execute(
        "SELECT project_id,task_id,device_id,worktree_id,files_scope FROM agent_runs "
        "WHERE tenant_id=? AND id=?",
        (row["tenant_id"], run_id),
    ).fetchone()
    if not run or not run["worktree_id"]:
        return None
    from services.agent_runtime.files_scope import FilesScopeError, normalize_scope
    from services.api.project_context import resolve_run_worktree

    worktree = resolve_run_worktree(
        db,
        str(row["tenant_id"]),
        str(run["worktree_id"]),
        project_id=str(run["project_id"]) if run["project_id"] else None,
        task_id=str(run["task_id"]) if run["task_id"] else None,
        device_id=str(run["device_id"]) if run["device_id"] else None,
        requested_run_id=str(run_id),
    )
    if not worktree:
        return None
    scope = run["files_scope"] if run["files_scope"] is not None else worktree["files_scope"]
    try:
        files_scope = normalize_scope(scope)
    except FilesScopeError as error:
        raise RuntimeError("Run files_scope is invalid") from error
    return {
        **worktree,
        "files_scope": files_scope,
        "requires_worktree": bool(run["project_id"] or run["task_id"]),
        "task_id": str(run["task_id"]) if run["task_id"] else None,
    }

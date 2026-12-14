"""委派处理器工厂（拆分方案 PR 8）。

原 `execute_agent_run` 内的 `delegate_handler` 与嵌套的 `run_child`。子 run
入口 `execute_agent_run` 由调用方注入，避免与 execute 模块形成导入环。
"""
from __future__ import annotations

from typing import Any

from services.api.routers.models import QueryRequest


def make_delegate_handler(
    *,
    default_db,
    auth,
    agent_id: str,
    parent_run_id: str,
    root_run_id: str | None,
    kb_id: str | None,
    depth: int,
    execution_context: dict[str, Any],
    emit,
    execute_run_fn,
):
    async def delegate_handler(
        step, arguments: dict[str, Any], db=None,
    ) -> dict[str, Any]:
        """Run one ``delegate_to_agent`` step as a nested, sandboxed Agent run.

        The planner may name any Agent it has heard of; this handler is the
        place that decides whether that Agent may actually be used. It goes
        through the same resolver and budget checks as the REST delegation
        path, then runs the child with a MEDIUM ceiling and no
        approval-required tools so a child can never launder a privileged
        action out of its parent.
        """
        from services.agent_runtime.delegation import (
            DelegateStep,
            DelegationError,
            execute_delegation,
        )

        child_db = db or default_db
        delegate_step = DelegateStep.from_arguments(step.step_id, arguments)

        async def run_child(
            kb, question, agent_id, *, existing_run_id, tool_policy,
            parent_run_id, delegation_depth, delegation_step_id,
            root_run_id, on_event,
        ):
            child_worktree_id = None
            child_task_id = execution_context.get("task_id")
            child_device_id = execution_context.get("device_id")
            parent_worktree_id = execution_context.get("worktree_id")
            if parent_worktree_id and child_task_id and existing_run_id:
                assigned = child_db.execute(
                    "SELECT worktree_id FROM agent_runs WHERE tenant_id=? AND id=?",
                    (auth["tenant"], existing_run_id),
                ).fetchone()
                if assigned and assigned["worktree_id"]:
                    child_worktree_id = str(assigned["worktree_id"])
                else:
                    candidate = child_db.execute(
                        "SELECT id FROM agent_worktrees WHERE tenant_id=? AND project_id=? "
                        "AND task_id=? AND device_id=? AND status='ready' AND id<>? "
                        "ORDER BY created_at,id LIMIT 1",
                        (auth["tenant"], execution_context.get("project_id"), child_task_id,
                         child_device_id, parent_worktree_id),
                    ).fetchone()
                    if candidate:
                        claimed = child_db.execute(
                            "UPDATE agent_worktrees SET status='reserved',assigned_run_id=?,updated_at=now() "
                            "WHERE tenant_id=? AND id=? AND status='ready' AND assigned_run_id IS NULL",
                            (existing_run_id, auth["tenant"], candidate["id"]),
                        ).rowcount
                        if claimed == 1:
                            child_worktree_id = str(candidate["id"])
                            child_db.commit()
            child_body = QueryRequest(
                question=question, agent_id=agent_id,
                project_id=execution_context.get("project_id") if child_task_id else None,
                task_id=child_task_id,
                device_id=child_device_id if child_worktree_id else None,
                worktree_id=child_worktree_id,
            )
            if child_task_id:
                child_db.execute(
                    "UPDATE agent_runs SET project_id=COALESCE(project_id,?),"
                    "task_id=COALESCE(task_id,?),device_id=COALESCE(device_id,?),"
                    "worktree_id=COALESCE(worktree_id,?),updated_at=CURRENT_TIMESTAMP "
                    "WHERE tenant_id=? AND id=?",
                    (execution_context.get("project_id"), child_task_id,
                     child_device_id if child_worktree_id else None, child_worktree_id,
                     auth["tenant"], existing_run_id),
                )
                child_db.commit()
            try:
                return await execute_run_fn(
                    kb,
                    child_body,
                    auth, child_db,
                    existing_run_id=existing_run_id,
                    tool_policy=tool_policy,
                    parent_run_id=parent_run_id,
                    delegation_depth=delegation_depth,
                    delegation_step_id=delegation_step_id,
                    root_run_id=root_run_id,
                    sandbox_profile="restricted",
                    on_event=on_event,
                    inherited_files_scope=execution_context.get("files_scope"),
                )
            except BaseException:
                if child_worktree_id:
                    child_db.execute(
                        "UPDATE agent_worktrees SET status='ready',assigned_run_id=NULL,updated_at=now() "
                        "WHERE tenant_id=? AND id=? AND assigned_run_id=? AND status='reserved'",
                        (auth["tenant"], child_worktree_id, existing_run_id),
                    )
                    child_db.commit()
                raise

        try:
            outcome = await execute_delegation(
                child_db,
                tenant_id=auth["tenant"],
                user_id=auth["sub"],
                auth=auth,
                parent_run_id=parent_run_id,
                root_run_id=root_run_id or parent_run_id,
                parent_agent_id=str(agent_id),
                parent_depth=depth,
                step=delegate_step,
                run_child=run_child,
                kb_id=kb_id,
                emit=emit,
            )
        except DelegationError as refusal:
            # A refusal is a real answer about authority, not a transient
            # tool failure: surface it as the step result so the planner can
            # route around it instead of retrying the same forbidden target.
            return {
                "delegated": False,
                "step_id": step.step_id,
                "error": str(refusal),
                "status": "denied",
            }
        return {"delegated": True, **outcome.as_dict()}

    return delegate_handler

"""Run 持久化阶段（拆分方案 PR 6）。

`execute_agent_run` 里“把 run 落库、预留 worktree、写用户消息、恢复审计”
这一段原样搬到这里。函数只做同步 DB 操作，调用方负责 commit 之后的
checkpoint 与事件推送。
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import HTTPException

from services.api.execution_events import ensure_execution_run


def persist_run(
    db,
    *,
    auth,
    run_id: str,
    existing,
    resume: bool,
    resume_approval_id: str | None,
    kb_id: str | None,
    agent_id: str,
    conversation_id: str,
    question: str,
    run_status: str,
    mode: str,
    schedule_id: str | None,
    parent_run_id: str | None,
    root_run_id: str | None,
    delegation_step_id: str | None,
    depth: int,
    profile: str,
    policy: dict[str, Any],
    snapshot: dict[str, Any] | None,
    project_id: str | None,
    task_id: str | None,
    requested_device_id: str | None,
    run_worktree: dict[str, Any] | None,
    run_files_scope: Any,
    repository_id: str | None,
    workspace_id: str | None,
    queue_only: bool,
    audit_fn,
) -> None:
    """写入或更新 ``agent_runs`` 及其关联记录，并提交事务。"""
    tenant_id = auth["tenant"]
    resume_count = int(existing["resume_count"] or 0) if existing is not None else 0
    if not existing:
        # 一棵任务树只认一个根：根运行的 root_run_id 就是自己，子运行沿父链继承。
        resolved_root_run_id = root_run_id or (parent_run_id and root_run_id) or run_id
        if parent_run_id and root_run_id is None:
            parent_root = db.execute(
                "SELECT root_run_id FROM agent_runs WHERE id=? AND tenant_id=?",
                (parent_run_id, tenant_id),
            ).fetchone()
            resolved_root_run_id = str(parent_root["root_run_id"]) if parent_root and parent_root["root_run_id"] else parent_run_id
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,conversation_id,"
            "question,status,allowed_tools,max_risk_level,parent_run_id,root_run_id,delegation_step_id,"
            "delegation_depth,sandbox_profile,"
            "project_id,agent_version_id,definition_snapshot,permission_mode,schedule_id,"
            "task_id,device_id,worktree_id,files_scope) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?::jsonb)",
            (
                run_id, tenant_id, auth["sub"], agent_id, kb_id, conversation_id,
                question, run_status,
                policy["allowed_tools"], policy["max_risk_level"],
                parent_run_id, resolved_root_run_id, delegation_step_id,
                depth, profile, project_id,
                snapshot["agent_version_id"] if snapshot else None,
                json.dumps(snapshot["definition_snapshot"], ensure_ascii=False, default=str) if snapshot else "{}",
                mode, schedule_id,
                task_id, requested_device_id, run_worktree["id"] if run_worktree else None,
                json.dumps(run_files_scope) if run_files_scope is not None else None,
            ),
        )
        if run_worktree:
            reserved = db.execute(
                "UPDATE agent_worktrees SET status='reserved',assigned_run_id=?,updated_at=now() "
                "WHERE tenant_id=? AND id=? AND status='ready' AND assigned_run_id IS NULL",
                (run_id, tenant_id, run_worktree["id"]),
            ).rowcount
            if reserved != 1:
                raise HTTPException(409, "Worktree has already been assigned")
        db.execute(
            "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,sequence_no) "
            "VALUES(?,?,?,?,'user',?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
            (str(uuid.uuid4()), tenant_id, conversation_id, run_id, question, conversation_id),
        )
    else:
        db.execute(
            "UPDATE agent_runs SET status='running',error='',project_id=COALESCE(project_id,?),"
            "task_id=COALESCE(task_id,?),device_id=COALESCE(device_id,?),"
            "worktree_id=COALESCE(worktree_id,?),files_scope=COALESCE(?::jsonb,files_scope),"
            "updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=?",
            (project_id, task_id, requested_device_id,
             run_worktree["id"] if run_worktree else None,
             json.dumps(run_files_scope) if run_files_scope is not None else None,
             run_id, tenant_id),
        )
        if resume:
            db.execute(
                "UPDATE agent_runs SET resume_count=resume_count+1 WHERE id=? AND tenant_id=?",
                (run_id, tenant_id),
            )
            resume_count += 1
    if project_id:
        db.execute(
            "UPDATE agent_conversations SET project_id=COALESCE(project_id,?) WHERE id=?",
            (project_id, conversation_id),
        )
    ensure_execution_run(
        db, tenant_id, run_id,
        status=run_status, created_by=auth["sub"], project_id=project_id,
        task_id=task_id, schedule_id=schedule_id, permission_mode=mode,
        repository_id=repository_id, workspace_id=workspace_id,
        worktree_id=run_worktree["id"] if run_worktree else None,
    )
    if run_worktree:
        db.execute(
            "UPDATE agent_worktrees SET status=?,updated_at=now() "
            "WHERE tenant_id=? AND id=? AND assigned_run_id=? AND status IN ('reserved','running')",
            ("reserved" if queue_only else "running", tenant_id, run_worktree["id"], run_id),
        )
    db.execute("UPDATE agent_conversations SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (conversation_id,))
    if resume:
        # 一次运行可能有多条审批记录；恢复审计带 approval_id，事后排查不会把
        # 中间某次批准误读成运行的终点。
        audit_fn(db, auth, "agent.run.resumed", "agent_run", run_id, {
            "approval_id": resume_approval_id, "resume_count": resume_count,
        })
    db.commit()

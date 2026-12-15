"""审批决策（拆分方案 PR 13）。

原 ``services/api/routers/agent.py`` 的 ``POST /api/tool-approvals/{id}/decision``：
校验管理员权限/职责分离/参数快照/授权，处理过期、外部 Harness、Temporal 与
本地执行三条路径；全部辅助函数通过 ``deps`` 传入，保持路由模块上的
monkeypatch（如 ``resume_run_in_background``）继续生效。
"""
from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool

from services.agent_runtime.orchestrator import tool_result_summary
from services.approval_workflow.approved_device import approved_device_context


def _finish_abandoned_wait(db, approval, reason: str) -> bool:
    """Only take over a terminal decision when no live broker owns the wait."""
    if not approval["run_id"]:
        return False
    free = db.execute(
        "SELECT pg_try_advisory_xact_lock(hashtextextended(?, 0)) AS acquired",
        (f"harness-wait:{approval['id']}",),
    ).fetchone()
    if not free["acquired"]:
        return False
    changed = db.execute(
        "UPDATE agent_runs SET status='failed',error=?,resume_owner=NULL,"
        "resume_lease_expires_at=NULL,updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND tenant_id=? AND status='waiting_approval' "
        "AND NOT EXISTS (SELECT 1 FROM tool_executions e WHERE e.run_id=agent_runs.id "
        "AND e.tenant_id=agent_runs.tenant_id AND e.status='waiting_approval')",
        (reason[:1000], approval["run_id"], approval["tenant_id"]),
    ).rowcount
    if changed:
        db.execute(
            "UPDATE execution_runs SET status='failed',completed_at=now() "
            "WHERE id=? AND tenant_id=? AND status NOT IN ('completed','cancelled','failed')",
            (approval["run_id"], approval["tenant_id"]),
        )
    return changed == 1


def sweep_harness_waits(db, tenant_id, emit):
    """Close abandoned waits even when nobody submits a late decision."""
    rows = db.execute(
        "SELECT a.*,e.run_id FROM agent_runs r "
        "JOIN tool_executions e ON e.run_id=r.id AND e.tenant_id=r.tenant_id "
        "JOIN tool_approvals a ON a.execution_id=e.id AND a.tenant_id=e.tenant_id "
        "WHERE r.tenant_id=? AND r.status='waiting_approval' AND e.step_id LIKE ? "
        "AND (a.status IN ('expired','rejected') OR (a.status='pending' AND a.expires_at<=now())) "
        "AND NOT EXISTS (SELECT 1 FROM tool_executions other JOIN tool_approvals newer "
        "ON newer.execution_id=other.id AND newer.tenant_id=other.tenant_id "
        "WHERE other.run_id=r.id AND other.tenant_id=r.tenant_id "
        "AND (newer.created_at,newer.id)>(a.created_at,a.id)) "
        "FOR UPDATE OF a, r SKIP LOCKED",
        (tenant_id, "harness:%"),
    ).fetchall()
    closed = []
    for row in rows:
        if row["status"] == "pending":
            db.execute(
                "UPDATE tool_approvals SET status='expired',resolved_at=now() WHERE id=? AND status='pending'",
                (row["id"],),
            )
            db.execute(
                "UPDATE tool_executions SET status='expired',completed_at=now() "
                "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                (row["execution_id"], tenant_id),
            )
        reason = (row["reason"] or "人工审批已拒绝") if row["status"] == "rejected" else "审批已过期"
        if _finish_abandoned_wait(db, row, reason):
            closed.append((str(row["run_id"]), reason, str(row["requested_by"])))
    db.commit()
    for run_id, reason, requester in closed:
        emit(tenant_id, run_id, {"type": "run", "run_id": run_id, "status": "failed",
                                 "error": reason}, created_by=requester)
    return len(closed)


async def decide_tool_approval(
    approval_id: str,
    body,
    background_tasks,
    auth,
    db,
    deps,
):
    deps.require_admin(db, auth)
    approval = db.execute("SELECT a.*,e.id AS execution_id,e.run_id,e.step_id,e.agent_id,e.tool_id,e.tool_name,e.arguments_json,e.tenant_id AS execution_tenant,t.transport,t.remote_name,t.version,t.input_schema_json,t.name AS tool_definition_name,s.endpoint_url,s.auth_env,s.protocol_version FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id LEFT JOIN tool_definitions t ON t.id=e.tool_id LEFT JOIN mcp_servers s ON s.id=t.server_id WHERE a.id=? AND a.tenant_id=?", (approval_id, auth["tenant"])).fetchone()
    if not approval:
        raise HTTPException(404, "Approval request not found")
    if approval["status"] != "pending":
        raise HTTPException(409, "Approval has already been resolved")
    # HARNESS-06: an external Harness is still blocked on this tool_response.
    # The decision endpoint records the human decision but must not execute the
    # write or resume the Run: the waiting broker owns that transition, so an
    # approved step cannot run twice and a cancelled Run cannot be revived.
    harness_approval = deps.is_harness_step(approval["step_id"])
    # PostgreSQL returns uuid.UUID for these columns while the token identity is
    # text; comparing the raw values would silently disable both guards.
    # 受控命令执行是“同一个人在手机上确认自己电脑上的操作”的产品路径，允许
    # 发起人自行批准；其余高风险工具仍要求另一名管理员，保持职责分离。
    is_device_command = deps.is_self_approvable_device_tool(
        approval["tool_name"], approval["transport"]
    )
    if str(approval["requested_by"]) == str(auth["sub"]) and not is_device_command:
        raise HTTPException(403, "A different tenant administrator must resolve this approval")
    if approval["approver_user_id"] and str(approval["approver_user_id"]) != str(auth["sub"]):
        raise HTTPException(403, "This approval is assigned to another administrator")
    digest = deps.snapshot_digest(approval["execution_tenant"], approval["requested_by"], approval["agent_id"], approval["tool_id"], approval["tool_name"], json.loads(approval["arguments_json"]))
    if not approval["arguments_sha256"] or digest != approval["arguments_sha256"]:
        raise HTTPException(409, "Approval arguments no longer match the requested snapshot")
    authorized = db.execute(
        "SELECT 1 FROM agent_tool_bindings b JOIN agent_definitions a ON a.id=b.agent_id "
        "JOIN tool_definitions t ON t.id=b.tool_id WHERE b.tenant_id=? AND b.agent_id=? "
        "AND b.tool_id=? AND b.enabled=TRUE AND a.tenant_id=? AND a.status='active' "
        "AND t.tenant_id=? AND t.name=? AND t.enabled=TRUE",
        (auth["tenant"], approval["agent_id"], approval["tool_id"], auth["tenant"], auth["tenant"], approval["tool_name"]),
    ).fetchone()
    if not authorized:
        raise HTTPException(409, "Agent tool authorization was revoked before approval execution")
    if deps.db_datetime(approval["expires_at"]) < datetime.now(UTC):
        changed = db.execute(
            "UPDATE tool_approvals SET status='expired',resolved_by=?,resolved_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='pending'", (auth["sub"], approval_id, auth["tenant"]),
        ).rowcount
        if changed != 1:
            db.rollback()
            raise HTTPException(409, "Approval has already been resolved")
        db.execute(
            "UPDATE tool_executions SET status='expired',completed_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
            (approval["execution_id"], auth["tenant"]),
        )
        if approval["run_id"] and not harness_approval:
            if approval["step_id"]:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error='Approval expired before a decision',completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND step_id=?",
                    (approval["run_id"], approval["step_id"]),
                )
            else:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error='Approval expired before a decision',completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                    (approval["run_id"], approval["tool_name"]),
                )
            db.execute(
                "UPDATE agent_runs SET status='failed',error='Approval expired before a decision',updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                (approval["run_id"], auth["tenant"]),
            )
        closed = harness_approval and _finish_abandoned_wait(db, approval, "Approval expired before a decision")
        db.commit()
        if approval["run_id"] and (not harness_approval or closed):
            deps.append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "step_finished", "step_id": str(approval["step_id"] or ""),
                 "tool": approval["tool_name"], "status": "failed", "duration_ms": 0,
                 "error": "Approval expired before a decision"},
                created_by=auth["sub"],
            )
            deps.append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "run", "run_id": str(approval["run_id"]), "status": "failed",
                 "error": "Approval expired before a decision"},
                created_by=auth["sub"],
            )
        raise HTTPException(410, "Approval request has expired")
    if harness_approval:
        # Record only the decision. The external Run is blocked inside the
        # broker, which re-verifies the binding and performs the approved write
        # exactly once after observing the committed status below.
        if body.decision == "rejected":
            changed = db.execute(
                "UPDATE tool_approvals SET status='rejected',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='pending'",
                (auth["sub"], body.reason, approval_id, auth["tenant"]),
            ).rowcount
            if changed != 1:
                db.rollback()
                raise HTTPException(409, "Approval has already been resolved")
            db.execute(
                "UPDATE tool_executions SET status='rejected',error=?,completed_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND status='waiting_approval'",
                (body.reason, approval["execution_id"]),
            )
            deps.audit(db, auth, "tool.approval.rejected", "tool_execution", approval["execution_id"],
                  {"approval_id": approval_id, "reason": body.reason, "source": "external_harness"})
            reason = body.reason or "人工审批已拒绝"
            closed = _finish_abandoned_wait(db, approval, reason)
            db.commit()
            if closed:
                deps.append_run_event(
                    auth["tenant"], str(approval["run_id"]),
                    {"type": "run", "run_id": str(approval["run_id"]), "status": "failed",
                     "error": reason[:1000]}, created_by=auth["sub"],
                )
            return {"approval_id": approval_id, "status": "rejected", "pending_execution": False}
        changed = db.execute(
            "UPDATE tool_approvals SET status='approved',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='pending'",
            (auth["sub"], body.reason, approval_id, auth["tenant"]),
        ).rowcount
        if changed != 1:
            db.rollback()
            raise HTTPException(409, "Approval has already been resolved")
        db.execute(
            "UPDATE tool_executions SET status='approved' WHERE id=? AND status='waiting_approval'",
            (approval["execution_id"],),
        )
        deps.audit(db, auth, "tool.approval.approved", "tool_execution", approval["execution_id"],
              {"approval_id": approval_id, "source": "external_harness"})
        db.commit()
        return {"approval_id": approval_id, "status": "approved", "pending_execution": True}
    temporal_address = os.getenv("IPX_TEMPORAL_ADDRESS", "").strip()
    if temporal_address:
        try:
            from temporalio.client import Client
            from services.approval_workflow.workflow import ApprovalWorkflow
            client = await Client.connect(temporal_address)
            await client.get_workflow_handle(f"ipx-approval-{approval_id}").signal(
                ApprovalWorkflow.decide, args=[body.decision.upper(), approval["arguments_sha256"], auth["sub"], body.reason]
            )
        except Exception as error:
            raise HTTPException(503, "Approval workflow is unavailable; no tool was executed") from error
        deps.audit(db, auth, "tool.approval.signaled", "tool_execution", approval["execution_id"], {"approval_id": approval_id, "decision": body.decision, "reason": body.reason})
        db.commit()
        return {"approval_id": approval_id, "status": "decision_accepted", "workflow_id": f"ipx-approval-{approval_id}"}
    if body.decision == "rejected":
        changed = db.execute("UPDATE tool_approvals SET status='rejected',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (auth["sub"], body.reason, approval_id)).rowcount
        if changed != 1:
            db.rollback()
            raise HTTPException(409, "Approval has already been resolved")
        db.execute("UPDATE tool_executions SET status='rejected',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (body.reason, approval["execution_id"]))
        # 拒绝是终态：没有 Temporal 时也要把运行和步骤一起收尾，不能让它挂在
        # waiting_approval 上等一个已经不可能到来的批准。
        if approval["run_id"]:
            if approval["step_id"]:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND step_id=? AND status='waiting_approval'",
                    (body.reason or "已拒绝这次工具调用", approval["run_id"], approval["step_id"]),
                )
            else:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                    (body.reason or "已拒绝这次工具调用", approval["run_id"], approval["tool_name"]),
                )
            db.execute(
                "UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                (body.reason or "已拒绝这次工具调用", approval["run_id"], auth["tenant"]),
            )
        deps.audit(db, auth, "tool.approval.rejected", "tool_execution", approval["execution_id"], {"approval_id": approval_id, "reason": body.reason})
        db.commit()
        if approval["run_id"]:
            deps.append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "step_finished", "step_id": str(approval["step_id"] or ""),
                 "tool": approval["tool_name"], "status": "failed", "duration_ms": 0,
                 "error": body.reason or "已拒绝这次工具调用"},
                created_by=auth["sub"],
            )
            deps.append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "run", "run_id": str(approval["run_id"]), "status": "failed",
                 "error": body.reason or "已拒绝这次工具调用"},
                created_by=auth["sub"],
            )
        return {"approval_id": approval_id, "status": "rejected"}
    # Claim the approval before calling a potentially side-effecting remote MCP
    # tool. A second callback must never dispatch the same operation twice.
    changed = db.execute("UPDATE tool_approvals SET status='approved',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (auth["sub"], body.reason, approval_id)).rowcount
    if changed != 1:
        db.rollback()
        raise HTTPException(409, "Approval has already been resolved")
    db.execute("UPDATE tool_executions SET status='running' WHERE id=? AND status='waiting_approval'", (approval["execution_id"],))
    db.commit()
    tool_started = time.monotonic()
    try:
        arguments = json.loads(approval["arguments_json"])
        if approval["transport"] == "mcp":
            # The approval path must use the same gateway as the runtime path:
            # otherwise an approved call would skip schema validation, the
            # circuit breaker and the audited tool version.
            # 远程 MCP 调用是同步 HTTP：放到线程池，别让一次慢端点占住事件循环。
            result = (
                await deps.run_in_threadpool(
                    deps.dispatch_remote_tool,
                    db, auth["tenant"],
                    {
                        "id": approval["tool_id"], "name": approval["tool_definition_name"],
                        "version": approval["version"], "remote_name": approval["remote_name"],
                        "input_schema_json": approval["input_schema_json"],
                        "endpoint_url": approval["endpoint_url"], "auth_env": approval["auth_env"],
                    },
                    arguments,
                    {"tenant_id": auth["tenant"], "user_id": auth["sub"],
                     "agent_id": str(approval["agent_id"]), "approval_id": approval_id},
                    deps.secret("IPX_INTERNAL_HMAC_SECRET"), approval["execution_id"],
                )
            )["result"]
        elif approval["transport"] == "device":
            # 审批只决定"允许执行"；真正跑在用户机器上的仍是设备自己。
            from services.agent_runtime.device_catalog import route_for_tool

            route = await deps.run_in_threadpool(route_for_tool, db, auth["tenant"], str(approval["tool_id"]))
            execution_context = await deps.run_in_threadpool(
                approved_device_context, db, approval,
            )
            route_device_id = route.get("device_id") if route else None
            if execution_context and route_device_id:
                if str(execution_context["device_id"]) != str(route_device_id):
                    raise RuntimeError("Approved device does not match the run worktree")
            # local_* tools have no catalog route: pin the device from the
            # verified worktree context instead of letting the gateway choose
            # an arbitrary online device.
            approved_device_id = route_device_id or (
                str(execution_context["device_id"]) if execution_context else None
            )
            result = await deps.run_in_threadpool(
                deps.call_device_tool,
                auth["tenant"], approval["tool_name"], arguments,
                run_id=approval["run_id"],
                device_id=approved_device_id,
                route=route,
                execution_context=execution_context,
            )
        elif approval["tool_name"] == deps.KNOWLEDGE_SEARCH:
            await deps.run_in_threadpool(deps.owned_kb, db, auth["tenant"], arguments["knowledge_base_id"])
            result = await deps.run_in_threadpool(
                deps.knowledge_rag_answer,
                db, auth["tenant"], arguments["knowledge_base_id"], arguments["query"],
                int(arguments.get("limit", 5)), auth["sub"], str(approval["agent_id"]),
            )
        else:
            raise RuntimeError("Tool transport is not available")
    except Exception as error:
        duration_ms = max(0, int((time.monotonic() - tool_started) * 1000))
        db.rollback()
        db.execute("UPDATE tool_executions SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], approval["execution_id"]))
        if approval["run_id"]:
            if approval["step_id"]:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND step_id=?",
                    (str(error)[:1000], approval["run_id"], approval["step_id"]),
                )
            else:
                db.execute(
                    "UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                    (str(error)[:1000], approval["run_id"], approval["tool_name"]),
                )
            db.execute(
                "UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                (str(error)[:1000], approval["run_id"], auth["tenant"]),
            )
        deps.audit(db, auth, "tool.approval.execution_failed", "tool_execution", approval["execution_id"], {"approval_id": approval_id})
        db.commit()
        if approval["run_id"]:
            deps.append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "step_finished", "step_id": str(approval["step_id"] or ""),
                 "tool": approval["tool_name"], "status": "failed", "duration_ms": duration_ms,
                 "error": str(error)[:1000]},
                created_by=auth["sub"],
            )
            deps.append_run_event(
                auth["tenant"], str(approval["run_id"]),
                {"type": "run", "run_id": str(approval["run_id"]), "status": "failed",
                 "error": str(error)[:1000]},
                created_by=auth["sub"],
            )
        raise HTTPException(502, "Approved tool execution failed") from error
    if approval["transport"] == "device":
        # 没有 Temporal 时由 API 直接执行已批准的设备调用：同样要进变更审阅。
        try:
            from services.agent_runtime.changes import record_device_result

            record_device_result(
                db, auth["tenant"],
                approval["run_id"] if approval["run_id"] else None,
                auth["sub"], approval["tool_name"], result,
            )
        except Exception:
            import logging

            logging.getLogger("ipx.api").warning(
                "could not record device change set", exc_info=True,
            )
    encoded = json.dumps(result, ensure_ascii=False, default=str)
    duration_ms = max(0, int((time.monotonic() - tool_started) * 1000))
    # 审计主表脱敏（G14）；agent_run_steps 是运行数据，保留原文供后续步骤使用。
    db.execute("UPDATE tool_executions SET status='completed',result_json=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (json.dumps(deps.redact_json(result), ensure_ascii=False, default=str), approval["execution_id"]))
    if approval["run_id"]:
        # 批准只放行被卡住的那一步：把结果写回步骤和幂等账本，然后让运行循环
        # 继续；后续步骤仍会独立过审批门，不会被这次批准批量放行。
        if approval["step_id"]:
            deps.record_completed_call(
                db, auth["tenant"], str(approval["run_id"]), str(approval["step_id"]),
                approval["tool_name"], arguments, result,
            )
            db.execute(
                "UPDATE agent_run_steps SET status='completed',result_json=?,error='',completed_at=CURRENT_TIMESTAMP "
                "WHERE run_id=? AND step_id=?",
                (encoded, approval["run_id"], approval["step_id"]),
            )
        else:
            db.execute(
                "UPDATE agent_run_steps SET status='completed',result_json=?,error='',completed_at=CURRENT_TIMESTAMP "
                "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                (encoded, approval["run_id"], approval["tool_name"]),
            )
        resume_owner = deps._new_resume_owner("resume")
        claimed = db.execute(
            "UPDATE agent_runs SET status='running',error='',resume_owner=?,resume_lease_expires_at=?,"
            "lease_generation=lease_generation+1,updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='waiting_approval' RETURNING lease_generation",
            (resume_owner, datetime.now(UTC) + deps.RESUME_LEASE, approval["run_id"], auth["tenant"]),
        ).fetchone()
        lease_generation = int(claimed["lease_generation"]) if claimed else None
    deps.audit(db, auth, "tool.approval.approved", "tool_execution", approval["execution_id"], {"approval_id": approval_id})
    if approval["run_id"]:
        deps.audit(db, auth, "agent.run.resumed", "agent_run", str(approval["run_id"]), {"approval_id": approval_id})
    db.commit()
    if approval["run_id"]:
        deps.append_run_event(
            auth["tenant"], str(approval["run_id"]),
            {"type": "step_finished", "step_id": str(approval["step_id"] or ""),
             "tool": approval["tool_name"], "status": "completed", "duration_ms": duration_ms,
             "result_summary": deps.tool_result_summary(result)},
            created_by=auth["sub"],
        )
        background_tasks.add_task(
            deps.resume_run_in_background, auth["tenant"], str(approval["requested_by"]),
            str(approval["run_id"]), resume_owner, lease_generation,
        )
    return {"approval_id": approval_id, "status": "approved", "result": result}


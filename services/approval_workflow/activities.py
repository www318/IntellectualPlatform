"""Approval state transition and one-shot tool execution.

The activity claims a pending row before any external side effect. Temporal
does not retry it automatically because a remote call can have an ambiguous
outcome after a worker crash; that case needs operator reconciliation.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import UTC, datetime

import httpx
from temporalio import activity

from services.api.database import connect
from services.api.execution_events import append_run_event
from services.api.retrieval import answer, search
from services.agent_runtime.approval_gate import is_self_approvable_device_tool, snapshot_digest
from services.agent_runtime.durable import record_completed_call
from services.agent_runtime.redaction import redact_json
from services.agent_runtime.mcp_gateway import dispatch_remote_tool
from services.api.secrets import secret


def _audit(db, tenant_id: str, actor_id: str | None, action: str, execution_id: str, details: dict) -> None:
    db.execute(
        "INSERT INTO audit_logs(id,tenant_id,user_id,action,resource_type,resource_id,details) VALUES(?,?,?,?,?,?,?)",
        # Ids are uuid.UUID on PostgreSQL, so the audit payload must tolerate
        # non-JSON scalars instead of aborting the approval activity.
        (str(uuid.uuid4()), tenant_id, actor_id, action, "tool_execution", str(execution_id),
         json.dumps(details, ensure_ascii=False, default=str)),
    )


def _approved_device_context(db, row) -> dict | None:
    """The worktree authorization a parked device call must execute under.

    An approval resumes a call that was planned as part of a scoped run.  The
    normal executor passes the resolved worktree so the device writes into the
    bound worktree instead of its default workspace; the approval activity is
    the other dispatch path and has to carry the same, freshly verified
    context.  Runs without a worktree intentionally keep the old behaviour.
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


@activity.defn
async def finish_approval(request: dict, decision: str, approver_user_id: str, reason: str = "") -> str:
    db = connect(request["tenant_id"])
    try:
        row = db.execute(
            "SELECT a.*,e.agent_id,e.tool_id,e.tool_name,e.arguments_json,e.run_id,e.step_id,e.tenant_id AS execution_tenant,"
            "t.transport,t.remote_name,t.version,t.input_schema_json,t.name AS tool_definition_name,"
            "s.endpoint_url,s.auth_env,s.protocol_version "
            "FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id "
            "JOIN tool_definitions t ON t.id=e.tool_id LEFT JOIN mcp_servers s ON s.id=t.server_id "
            "WHERE a.id=? AND a.tenant_id=? AND a.execution_id=?",
            (request["approval_id"], request["tenant_id"], request["execution_id"]),
        ).fetchone()
        if not row or row["status"] != "pending":
            raise RuntimeError("Approval is unavailable or already processed")
        args = json.loads(row["arguments_json"])
        digest = snapshot_digest(row["execution_tenant"], row["requested_by"], row["agent_id"], row["tool_id"], row["tool_name"], args)
        if digest != row["arguments_sha256"] or digest != request["arguments_sha256"]:
            raise RuntimeError("Approval snapshot changed")
        if decision in {"APPROVED", "REJECTED"}:
            # PostgreSQL returns uuid.UUID from these columns; the signal carries text.
            # 设备上的操作（命令执行与 Computer Use）由同一个人确认自己电脑上的事；
            # 其余高风险工具保持第二名管理员审批。
            self_approval_allowed = is_self_approvable_device_tool(
                row["tool_name"], row["transport"]
            )
            wrong_approver = str(approver_user_id) != str(row["approver_user_id"])
            self_approval = str(approver_user_id) == str(row["requested_by"])
            if wrong_approver or (self_approval and not self_approval_allowed):
                raise RuntimeError("Decision was not made by the assigned approver")
        expires_at = row["expires_at"]
        if isinstance(expires_at, str):
            expires_at = datetime.fromisoformat(expires_at)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if decision == "EXPIRED" or expires_at <= datetime.now(UTC):
            db.execute("UPDATE tool_approvals SET status='expired',resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (row["id"],))
            db.execute("UPDATE tool_executions SET status='expired',completed_at=CURRENT_TIMESTAMP WHERE id=?", (row["execution_id"],))
            if row["step_id"]:
                db.execute("UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                           "WHERE run_id=? AND step_id=? AND status='waiting_approval'",
                           ("Approval expired before a decision", row["run_id"], row["step_id"]))
            else:
                db.execute("UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                           "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                           ("Approval expired before a decision", row["run_id"], row["tool_name"]))
            db.execute("UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                       ("Approval expired before a decision", row["run_id"], row["tenant_id"]))
            _audit(db, row["tenant_id"], None, "tool.approval.expired", row["execution_id"], {"approval_id": row["id"]})
            db.commit()
            if row["run_id"]:
                append_run_event(
                    str(row["tenant_id"]), str(row["run_id"]),
                    {"type": "step_finished", "step_id": str(row["step_id"] or ""),
                     "tool": row["tool_name"], "status": "failed", "duration_ms": 0,
                     "error": "Approval expired before a decision"},
                    created_by=str(row["requested_by"] or "") or None,
                )
                append_run_event(
                    str(row["tenant_id"]), str(row["run_id"]),
                    {"type": "run", "run_id": str(row["run_id"]), "status": "failed",
                     "error": "Approval expired before a decision"},
                    created_by=str(row["requested_by"] or "") or None,
                )
            return "EXPIRED"
        if decision == "REJECTED":
            reject_reason = (reason or "").strip()[:500]
            message = "Tool call was rejected by the approver"
            if reject_reason:
                message = f"{message}: {reject_reason}"
            db.execute("UPDATE tool_approvals SET status='rejected',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (approver_user_id, reject_reason, row["id"]))
            db.execute("UPDATE tool_executions SET status='rejected',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (message, row["execution_id"]))
            if row["step_id"]:
                db.execute("UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                           "WHERE run_id=? AND step_id=? AND status='waiting_approval'",
                           (message, row["run_id"], row["step_id"]))
            else:
                db.execute("UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                           "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                           (message, row["run_id"], row["tool_name"]))
            db.execute("UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                       (message, row["run_id"], row["tenant_id"]))
            _audit(db, row["tenant_id"], approver_user_id, "tool.approval.rejected", row["execution_id"], {"approval_id": row["id"], "reason": reject_reason})
            db.commit()
            if row["run_id"]:
                append_run_event(
                    str(row["tenant_id"]), str(row["run_id"]),
                    {"type": "step_finished", "step_id": str(row["step_id"] or ""),
                     "tool": row["tool_name"], "status": "failed", "duration_ms": 0,
                     "error": message},
                    created_by=approver_user_id,
                )
                append_run_event(
                    str(row["tenant_id"]), str(row["run_id"]),
                    {"type": "run", "run_id": str(row["run_id"]), "status": "failed", "error": message},
                    created_by=approver_user_id,
                )
            return "REJECTED"
        if decision != "APPROVED":
            raise RuntimeError("Invalid approval decision")
        authorized = db.execute(
            "SELECT 1 FROM agent_tool_bindings b JOIN agent_definitions a ON a.id=b.agent_id "
            "JOIN tool_definitions t ON t.id=b.tool_id WHERE b.tenant_id=? AND b.agent_id=? "
            "AND b.tool_id=? AND b.enabled=TRUE AND a.status='active' AND t.enabled=TRUE AND t.name=?",
            (row["tenant_id"], row["agent_id"], row["tool_id"], row["tool_name"]),
        ).fetchone()
        if not authorized:
            raise RuntimeError("Agent tool binding was revoked")
        changed = db.execute("UPDATE tool_approvals SET status='approved',resolved_by=?,resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (approver_user_id, row["id"])).rowcount
        if changed != 1:
            raise RuntimeError("Approval was already claimed")
        db.execute("UPDATE tool_executions SET status='running' WHERE id=? AND status='waiting_approval'", (row["execution_id"],))
        _audit(db, row["tenant_id"], approver_user_id, "tool.approval.approved", row["execution_id"], {"approval_id": row["id"], "arguments_sha256": digest})
        db.commit()
        tool_started = time.monotonic()
        try:
            if row["transport"] == "mcp":
                # Approved calls go through the gateway too: schema validation,
                # the circuit breaker and the audited tool version must all run.
                result = dispatch_remote_tool(
                    db, row["tenant_id"],
                    {
                        "id": row["tool_id"], "name": row["tool_definition_name"],
                        "version": row["version"], "remote_name": row["remote_name"],
                        "input_schema_json": row["input_schema_json"],
                        "endpoint_url": row["endpoint_url"], "auth_env": row["auth_env"],
                    },
                    args,
                    {"tenant_id": row["tenant_id"], "user_id": str(row["requested_by"]),
                     "agent_id": str(row["agent_id"]), "approval_id": row["id"]},
                    secret("IPX_INTERNAL_HMAC_SECRET"), row["execution_id"],
                )["result"]
            elif row["transport"] == "device":
                # Device tools never touch the MCP gateway; the device channel
                # is the transport and the gateway only forwards the frame.
                from services.agent_runtime.device_tools import call_device_tool
                from services.agent_runtime.device_catalog import route_for_tool

                route = route_for_tool(db, str(row["tenant_id"]), str(row["tool_id"]))
                execution_context = _approved_device_context(db, row)
                if execution_context and route and route.get("device_id"):
                    if str(execution_context["device_id"]) != str(route["device_id"]):
                        raise RuntimeError("Approved device does not match the run worktree")
                result = call_device_tool(
                    str(row["tenant_id"]),
                    str(row["tool_definition_name"]),
                    args,
                    timeout_ms=int(args.get("timeout_ms") or 30_000),
                    run_id=str(row["run_id"]) if row["run_id"] else None,
                    device_id=route.get("device_id") if route else None,
                    route=route,
                    execution_context=execution_context,
                )
            elif row["tool_name"] == "knowledge_search":
                kb = db.execute("SELECT id FROM knowledge_bases WHERE id=? AND tenant_id=?", (args["knowledge_base_id"], row["tenant_id"])).fetchone()
                if not kb:
                    raise RuntimeError("Knowledge base is unavailable")
                docs = [dict(item) for item in db.execute("SELECT id,filename,content FROM documents WHERE tenant_id=? AND knowledge_base_id=? AND status='indexed'", (row["tenant_id"], args["knowledge_base_id"])).fetchall()]
                hits = search(args["query"], docs, int(args.get("limit", 5)))
                result = {"answer": answer(args["query"], hits), "citations": hits}
            else:
                raise RuntimeError("Tool transport is unavailable")
            if row["transport"] == "device":
                # 审批通过的写入/命令同样属于这一轮运行，必须进入变更审阅。
                # 记录失败不能让已经落盘的操作回滚成失败。
                try:
                    from services.agent_runtime.changes import record_device_result

                    record_device_result(
                        db,
                        str(row["tenant_id"]),
                        str(row["run_id"]) if row["run_id"] else None,
                        str(row["requested_by"]) if row["requested_by"] else None,
                        str(row["tool_name"]),
                        result,
                    )
                except Exception:
                    import logging

                    logging.getLogger("ipx.approval").warning(
                        "could not record device change set", exc_info=True,
                    )
            db.execute("UPDATE tool_executions SET status='completed',result_json=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (json.dumps(redact_json(result), ensure_ascii=False, default=str), row["execution_id"]))
            # The phone timeline reads agent_run_steps, not tool_executions; keep
            # the parked step in sync with the approval it was waiting for.
            if row["step_id"]:
                db.execute(
                    "UPDATE agent_run_steps SET status='completed',result_json=?,error='',completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND step_id=?",
                    (json.dumps(result, ensure_ascii=False, default=str), row["run_id"], row["step_id"]),
                )
            else:
                # Legacy approval rows have no step id; fall back to the tool
                # name match the old implementation used.
                db.execute(
                    "UPDATE agent_run_steps SET status='completed',result_json=?,error='',completed_at=CURRENT_TIMESTAMP "
                    "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                    (json.dumps(result, ensure_ascii=False, default=str), row["run_id"], row["tool_name"]),
                )
            # Record the completed call under the same step identity as the run
            # ledger: the executor released its claim when it paused, so without
            # this a resumed run would open a second approval for the same step.
            if row["run_id"] and row["step_id"]:
                record_completed_call(
                    db, str(row["tenant_id"]), str(row["run_id"]), str(row["step_id"]),
                    str(row["tool_definition_name"]), args, result,
                )
            # The run was parked by the agent runtime. An approval is a resume
            # point, not the end of the run: the resume activity hands control
            # back to the main loop, which is also the single writer that flips
            # the run to running. Writing that here would race the resume claim.
            _audit(db, row["tenant_id"], approver_user_id, "agent.run.resumed", row["execution_id"], {
                "approval_id": row["id"], "run_id": str(row["run_id"] or ""),
                "step_id": str(row["step_id"] or ""),
            })
            _audit(db, row["tenant_id"], approver_user_id, "tool.execution.completed", row["execution_id"], {"approval_id": row["id"]})
            db.commit()
            if row["run_id"]:
                append_run_event(
                    str(row["tenant_id"]), str(row["run_id"]),
                    {"type": "step_finished", "step_id": str(row["step_id"] or ""),
                     "tool": row["tool_name"], "status": "completed",
                     "duration_ms": max(0, int((time.monotonic() - tool_started) * 1000)),
                     "result_summary": "批准的工具调用已完成"},
                    created_by=approver_user_id,
                )
            return "COMPLETED"
        except Exception as error:
            # A failed query aborts the transaction; without rollback even the
            # failure bookkeeping is lost and the execution stays "running".
            db.rollback()
            duration_ms = max(0, int((time.monotonic() - tool_started) * 1000))
            db.execute("UPDATE tool_executions SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], row["execution_id"]))
            if row["step_id"]:
                db.execute("UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                           "WHERE run_id=? AND step_id=?",
                           (str(error)[:1000], row["run_id"], row["step_id"]))
            else:
                db.execute("UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                           "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                           (str(error)[:1000], row["run_id"], row["tool_name"]))
            db.execute("UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                       (str(error)[:1000], row["run_id"], row["tenant_id"]))
            _audit(db, row["tenant_id"], approver_user_id, "tool.execution.failed", row["execution_id"], {"approval_id": row["id"]})
            db.commit()
            if row["run_id"]:
                append_run_event(
                    str(row["tenant_id"]), str(row["run_id"]),
                    {"type": "step_finished", "step_id": str(row["step_id"] or ""),
                     "tool": row["tool_name"], "status": "failed", "duration_ms": duration_ms,
                     "error": str(error)[:1000]},
                    created_by=approver_user_id,
                )
                append_run_event(
                    str(row["tenant_id"]), str(row["run_id"]),
                    {"type": "run", "run_id": str(row["run_id"]), "status": "failed",
                     "error": str(error)[:1000]},
                    created_by=approver_user_id,
                )
            raise
    finally:
        db.close()


@activity.defn
async def resume_agent_run(request: dict) -> str:
    """把已批准的运行交还给 API 的主运行循环。

    这里不执行任何工具：审批链路只负责“放行一次调用”，续跑必须回到真正的
    运行循环，逐步骤再过审批门、复用幂等账本，否则一次批准会悄悄放大成对后续
    所有副作用步骤的批量授权。
    """
    run_id = ""
    db = connect(request["tenant_id"])
    try:
        row = db.execute(
            "SELECT run_id FROM tool_executions WHERE id=? AND tenant_id=?",
            (request["execution_id"], request["tenant_id"]),
        ).fetchone()
        run_id = str(row["run_id"]) if row and row["run_id"] else ""
    finally:
        db.close()
    if not run_id:
        # 独立的 MCP 审批没有 Agent 运行可续跑。
        return "NO_RUN"

    base = os.getenv("IPX_API_URL", "http://api:8000").rstrip("/")
    path = f"/api/internal/agent/runs/{run_id}/resume"
    try:
        # 内部恢复端点要求 HMAC 签名：把租户与 run_id（在 path 里）绑定在一起，
        # 共享密钥持有者不能换租户名续跑别处的运行。
        from services.api.internal_auth import signed_headers

        headers = signed_headers("POST", path, tenant_id=request["tenant_id"], body=b"")
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=30.0, write=10.0, pool=5.0)
        ) as client:
            response = await client.post(
                f"{base}{path}",
                params={"tenant_id": request["tenant_id"]},
                headers=headers,
            )
    except (RuntimeError, httpx.HTTPError) as error:
        _fail_unresumed_run(request["tenant_id"], run_id, f"运行恢复失败：{error}")
        raise RuntimeError(f"resume dispatch failed: {error}") from error
    if response.status_code >= 400:
        detail = response.text[:300]
        _fail_unresumed_run(request["tenant_id"], run_id, f"运行恢复被拒绝（{response.status_code}）：{detail}")
        raise RuntimeError(f"resume dispatch failed: {response.status_code} {detail}")
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if isinstance(payload, dict) and payload.get("accepted") is False:
        # 运行已经进入终态，或另一次恢复已经接管：对工作流是幂等成功，
        # 不是可重试错误，避免重试风暴和误导性的失败日志。
        return "SKIPPED"
    return "RESUMING"


def _fail_unresumed_run(tenant_id: str, run_id: str, message: str) -> None:
    """恢复调度失败时把运行落到明确的 failed，而不是无声地停在 running。"""
    db = connect(tenant_id)
    try:
        db.execute(
            "UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status IN ('running','waiting_approval')",
            (message[:1000], run_id, tenant_id),
        )
        db.execute(
            "UPDATE execution_runs SET status='failed',completed_at=now() WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        )
        db.commit()
    finally:
        db.close()

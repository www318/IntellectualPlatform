"""Approval state transition and one-shot tool execution.

The activity claims a pending row before any external side effect. Temporal
does not retry it automatically because a remote call can have an ambiguous
outcome after a worker crash; that case needs operator reconciliation.
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from temporalio import activity

from services.api.database import connect
from services.api.retrieval import answer, search
from services.agent_runtime.approval_gate import is_self_approvable_device_tool, snapshot_digest
from services.agent_runtime.execution import result_to_answer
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


@activity.defn
async def finish_approval(request: dict, decision: str, approver_user_id: str, reason: str = "") -> str:
    db = connect(request["tenant_id"])
    try:
        row = db.execute(
            "SELECT a.*,e.agent_id,e.tool_id,e.tool_name,e.arguments_json,e.run_id,e.tenant_id AS execution_tenant,"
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
            db.execute("UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                       "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                       ("Approval expired before a decision", row["run_id"], row["tool_name"]))
            db.execute("UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                       ("Approval expired before a decision", row["run_id"], row["tenant_id"]))
            _audit(db, row["tenant_id"], None, "tool.approval.expired", row["execution_id"], {"approval_id": row["id"]})
            db.commit()
            return "EXPIRED"
        if decision == "REJECTED":
            reject_reason = (reason or "").strip()[:500]
            message = "Tool call was rejected by the approver"
            if reject_reason:
                message = f"{message}: {reject_reason}"
            db.execute("UPDATE tool_approvals SET status='rejected',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (approver_user_id, reject_reason, row["id"]))
            db.execute("UPDATE tool_executions SET status='rejected',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (message, row["execution_id"]))
            db.execute("UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                       "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                       (message, row["run_id"], row["tool_name"]))
            db.execute("UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                       (message, row["run_id"], row["tenant_id"]))
            _audit(db, row["tenant_id"], approver_user_id, "tool.approval.rejected", row["execution_id"], {"approval_id": row["id"], "reason": reject_reason})
            db.commit()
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

                result = call_device_tool(
                    str(row["tenant_id"]),
                    str(row["tool_definition_name"]),
                    args,
                    timeout_ms=int(args.get("timeout_ms") or 30_000),
                    run_id=str(row["run_id"]) if row["run_id"] else None,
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
            db.execute("UPDATE tool_executions SET status='completed',result_json=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (json.dumps(result, ensure_ascii=False, default=str), row["execution_id"]))
            # The phone timeline reads agent_run_steps, not tool_executions; keep
            # the parked step in sync with the approval it was waiting for.
            db.execute(
                "UPDATE agent_run_steps SET status='completed',result_json=?,error='',completed_at=CURRENT_TIMESTAMP "
                "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                (json.dumps(result, ensure_ascii=False, default=str), row["run_id"], row["tool_name"]),
            )
            # The MCP result is an envelope; the run answer is its readable text,
            # never the raw JSON.
            answer_text = result_to_answer(result)
            # The run was parked by the agent runtime; the approved execution is
            # its continuation, so this is where it becomes completed.
            db.execute("UPDATE agent_runs SET status='completed',answer=?,updated_at=CURRENT_TIMESTAMP "
                       "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                       (str(answer_text)[:4000], row["run_id"], row["tenant_id"]))
            _audit(db, row["tenant_id"], approver_user_id, "tool.execution.completed", row["execution_id"], {"approval_id": row["id"]})
            db.commit()
            return "COMPLETED"
        except Exception as error:
            # A failed query aborts the transaction; without rollback even the
            # failure bookkeeping is lost and the execution stays "running".
            db.rollback()
            db.execute("UPDATE tool_executions SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], row["execution_id"]))
            db.execute("UPDATE agent_run_steps SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                       "WHERE run_id=? AND tool_name=? AND status='waiting_approval'",
                       (str(error)[:1000], row["run_id"], row["tool_name"]))
            db.execute("UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                       (str(error)[:1000], row["run_id"], row["tenant_id"]))
            _audit(db, row["tenant_id"], approver_user_id, "tool.execution.failed", row["execution_id"], {"approval_id": row["id"]})
            db.commit()
            raise
    finally:
        db.close()

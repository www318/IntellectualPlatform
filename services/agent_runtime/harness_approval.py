"""HARNESS-06: bind an external Harness tool call to a human approval.

The existing ``tool_approvals`` table stays the single source of truth. This
module adds only what the *external* path needs:

* a stable step identity derived from ``(run_id, request_id)`` so a replayed
  request cannot execute twice through the durable ledger;
* a gate that pauses the Run in ``waiting_approval`` while the Harness process
  is blocked on ``tool_response``, then resumes the same Run once a human
  decides;
* a grant verifier the executor uses to skip the approval gate *only* for that
  exact approval, Run, step, tool, tool id and argument snapshot.

Everything here fails closed: an approval that expired, was rejected, belongs
to another Run, or no longer matches its argument digest never authorizes a
write. There is no automatic approval and no automatic retry.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from dataclasses import dataclass
from typing import Any

from services.agent_runtime.approval_gate import snapshot_digest

#: Prefix of the ``tool_executions.step_id`` written for a Harness approval.
#: Server-side code writes it, never the Harness payload, so it cannot be forged
#: through ``ipx-tool-proxy-v1``.
HARNESS_STEP_PREFIX = "harness:"

DEFAULT_APPROVAL_WAIT_SECONDS = 240
MIN_APPROVAL_WAIT_SECONDS = 5
MAX_APPROVAL_WAIT_SECONDS = 540
DEFAULT_POLL_INTERVAL = 0.5

TERMINAL_RUN_STATUSES = {"completed", "failed", "cancelled"}


def harness_step_id(run_id: str, request_id: str) -> str:
    """Stable identity for one proxied request inside one Run.

    ``request_id`` is the Harness-side id. Deriving the step id from it (instead
    of a fresh UUID) makes the durable ledger replay the recorded result for a
    repeated request instead of performing the write twice.
    """
    raw = f"{run_id}\x00{request_id}".encode("utf-8")
    return f"{HARNESS_STEP_PREFIX}{hashlib.sha256(raw).hexdigest()[:32]}"


def is_harness_step(step_id: str | None) -> bool:
    return str(step_id or "").startswith(HARNESS_STEP_PREFIX)


def approval_wait_seconds() -> int:
    try:
        value = int(os.getenv("IPX_HARNESS_APPROVAL_WAIT_SECONDS", str(DEFAULT_APPROVAL_WAIT_SECONDS)))
    except (TypeError, ValueError):
        return DEFAULT_APPROVAL_WAIT_SECONDS
    return max(MIN_APPROVAL_WAIT_SECONDS, min(MAX_APPROVAL_WAIT_SECONDS, value))


@dataclass(frozen=True)
class ApprovalOutcome:
    granted: bool
    approval_id: str = ""
    code: str = ""
    reason: str = ""


@dataclass(frozen=True)
class ApprovalGrant:
    approval_id: str
    step_id: str


def verify_approval_grant(
    db,
    grant: ApprovalGrant | dict[str, Any] | None,
    *,
    tenant_id: str,
    run_id: str,
    step_id: str,
    tool_name: str,
    tool_id: str,
    identity: dict[str, str],
    arguments: dict[str, Any],
) -> bool:
    """Whether this approval authorizes exactly this call, once.

    The executor calls this at the moment it would otherwise pause. A mismatched
    Run, step, tool, tool id, argument digest or non-approved status returns
    ``False`` so the normal approval path runs (and fails closed if it cannot).
    """
    if isinstance(grant, dict):
        grant = ApprovalGrant(
            approval_id=str(grant.get("approval_id") or ""),
            step_id=str(grant.get("step_id") or ""),
        )
    if not grant or not grant.approval_id or not grant.step_id:
        return False
    if grant.step_id != step_id or not is_harness_step(step_id):
        return False
    row = db.execute(
        "SELECT a.status,a.arguments_sha256,e.run_id,e.step_id,e.tool_name,e.tool_id,e.tenant_id "
        "FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id "
        "WHERE a.id=? AND a.tenant_id=?",
        (grant.approval_id, tenant_id),
    ).fetchone()
    if row is None or str(row["status"]) != "approved":
        return False
    # A cancellation that landed between the gate's resume and dispatch must
    # still win. This is the last DB-visible check before the write executes.
    run_row = db.execute(
        "SELECT status FROM agent_runs WHERE id=? AND tenant_id=?",
        (run_id, tenant_id),
    ).fetchone()
    if run_row is None or str(run_row["status"]) != "running":
        return False
    if str(row["run_id"] or "") != str(run_id):
        return False
    if str(row["step_id"] or "") != str(step_id):
        return False
    if str(row["tool_name"] or "") != str(tool_name):
        return False
    if str(row["tool_id"] or "") != str(tool_id):
        return False
    expected = snapshot_digest(
        tenant_id, identity.get("user_id", ""), identity.get("agent_id", ""),
        tool_id, tool_name, arguments,
    )
    return bool(row["arguments_sha256"]) and str(row["arguments_sha256"]) == expected


class HarnessApprovalGate:
    """Pause one external Run until an administrator decides its tool call."""

    def __init__(
        self,
        db,
        *,
        tenant_id: str,
        identity: dict[str, str],
        run_id: str,
        wait_seconds: int | None = None,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        on_waiting=None,
    ) -> None:
        self.db = db
        self.tenant_id = tenant_id
        self.identity = identity
        self.run_id = run_id
        self.wait_seconds = wait_seconds or approval_wait_seconds()
        self.poll_interval = max(0.01, float(poll_interval))
        self.on_waiting = on_waiting

    # ------------------------------------------------------------------
    # Decision lifecycle

    async def request(
        self,
        *,
        step_id: str,
        tool_id: str,
        tool_name: str,
        transport: str,
        risk_level: str,
        arguments: dict[str, Any],
    ) -> ApprovalOutcome:
        from services.agent_runtime.execution import open_tool_approval

        if not self._run_is_running():
            return ApprovalOutcome(False, code="tool_proxy.run_cancelled",
                                   reason="Run 已结束或已取消，审批不再可用")

        approval_id = open_tool_approval(
            self.db, self.tenant_id, self.identity,
            {"id": tool_id, "name": tool_name, "transport": transport, "risk_level": risk_level},
            arguments, self.run_id, step_id,
        )
        if not approval_id:
            return ApprovalOutcome(
                False, code="tool_proxy.approval_unavailable",
                reason="当前租户没有可用的第二名管理员，无法创建审批",
            )
        # The gate keeps its database session across polling commits. PostgreSQL
        # drops this lock on process loss; a decision must never block on it.
        key = f"harness-wait:{approval_id}"
        self.db.execute("SELECT pg_advisory_lock(hashtextextended(?, 0))", (key,))
        try:
            claimed = self.db.execute(
                "UPDATE agent_runs SET status='waiting_approval',updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='running' "
                "AND EXISTS (SELECT 1 FROM tool_approvals WHERE id=? AND tenant_id=? AND status='pending')",
                (self.run_id, self.tenant_id, approval_id, self.tenant_id),
            ).rowcount
            if claimed != 1:
                self._expire(approval_id)
                self.db.commit()
                return ApprovalOutcome(False, code="tool_proxy.run_cancelled",
                                       reason="Run 在等待审批前已结束或已取消")
            self.db.commit()
            if self.on_waiting is not None:
                try:
                    self.on_waiting(approval_id, tool_name, step_id)
                except Exception:
                    # Observability must never turn a pending approval into a failure.
                    pass

            try:
                return await self._wait(approval_id, step_id, tool_id, tool_name, arguments)
            except asyncio.CancelledError:
                self._abort_wait(approval_id, "Run ended while waiting for approval")
                raise
        finally:
            self.db.rollback()
            self.db.execute("SELECT pg_advisory_unlock(hashtextextended(?, 0))", (key,))
            self.db.commit()

    async def _wait(self, approval_id: str, step_id: str, tool_id: str, tool_name: str,
                    arguments: dict[str, Any]) -> ApprovalOutcome:
        deadline = time.monotonic() + self.wait_seconds
        while True:
            self._fresh_read()
            run = self.db.execute(
                "SELECT status FROM agent_runs WHERE id=? AND tenant_id=?",
                (self.run_id, self.tenant_id),
            ).fetchone()
            if run is None or str(run["status"]) in TERMINAL_RUN_STATUSES:
                # Cancellation wins over a decision that may have landed in the
                # same tick: a cancelled Run must never execute the grant.
                self._abort_wait(approval_id, "Run ended while waiting for approval")
                return ApprovalOutcome(False, code="tool_proxy.run_cancelled",
                                       reason="Run 已取消或结束，审批不再有效")
            approval = self.db.execute(
                "SELECT status FROM tool_approvals WHERE id=? AND tenant_id=?",
                (approval_id, self.tenant_id),
            ).fetchone()
            if approval is None:
                self._restore_running()
                self.db.commit()
                return ApprovalOutcome(False, code="tool_proxy.approval_unavailable",
                                       reason="审批记录不存在")
            status = str(approval["status"])
            if status == "approved":
                if not self._binding_matches(approval_id, step_id, tool_id, tool_name, arguments):
                    self._abort_wait(approval_id, "Approval arguments no longer match the request")
                    return ApprovalOutcome(
                        False, code="tool_proxy.approval_binding_mismatch",
                        reason="审批绑定的参数、Run、步骤或工具与本次请求不一致",
                    )
                if not self._resume_running():
                    self._abort_wait(approval_id, "Run was cancelled before the approved call started")
                    return ApprovalOutcome(
                        False, code="tool_proxy.run_cancelled",
                        reason="Run 在批准生效前已被取消，授权不再有效",
                    )
                self.db.commit()
                return ApprovalOutcome(True, approval_id=approval_id)
            if status in {"rejected", "expired"}:
                self._restore_running()
                self.db.commit()
                code = "tool_proxy.approval_rejected" if status == "rejected" else "tool_proxy.approval_expired"
                reason = "人工审批已拒绝" if status == "rejected" else "审批已过期"
                return ApprovalOutcome(False, code=code, reason=reason)
            if time.monotonic() >= deadline:
                expired = self._expire(approval_id)
                self.db.commit()
                if expired:
                    self._restore_running()
                    self.db.commit()
                    return ApprovalOutcome(
                        False, code="tool_proxy.approval_timeout",
                        reason=f"等待人工审批超过 {self.wait_seconds}s，已过期",
                    )
                continue
            await asyncio.sleep(self.poll_interval)

    # ------------------------------------------------------------------
    # Post-decision bookkeeping

    def complete(self, outcome: ApprovalOutcome, *, status: str, result: Any = None,
                 error: str = "") -> None:
        """Record the actual execution result on the approval's execution row."""
        if not outcome.granted:
            return
        state = status if status in {"completed", "failed", "uncertain", "cancelled"} else "failed"
        encoded = json.dumps(result, ensure_ascii=False, default=str) if result is not None else None
        self.db.execute(
            "UPDATE tool_executions SET status=?,result_json=?,error=?,completed_at=CURRENT_TIMESTAMP "
            "WHERE id=(SELECT execution_id FROM tool_approvals WHERE id=? AND tenant_id=?)",
            (state, encoded, (error or "")[:1000], outcome.approval_id, self.tenant_id),
        )
        self.db.commit()

    # ------------------------------------------------------------------
    # Helpers

    def _fresh_read(self) -> None:
        # End any read transaction so the next SELECT observes the decision
        # written by another API worker.
        try:
            self.db.commit()
        except Exception:
            self.db.rollback()

    def _run_is_running(self) -> bool:
        self._fresh_read()
        row = self.db.execute(
            "SELECT status FROM agent_runs WHERE id=? AND tenant_id=?",
            (self.run_id, self.tenant_id),
        ).fetchone()
        return bool(row and str(row["status"]) == "running")

    def _resume_running(self) -> bool:
        changed = self.db.execute(
            "UPDATE agent_runs SET status='running',updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
            (self.run_id, self.tenant_id),
        ).rowcount
        return changed == 1

    def _restore_running(self) -> None:
        self._resume_running()

    def _expire(self, approval_id: str) -> bool:
        changed = self.db.execute(
            "UPDATE tool_approvals SET status='expired',reason=?,resolved_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND tenant_id=? AND status='pending'",
            ("Approval wait ended before a decision", approval_id, self.tenant_id),
        ).rowcount
        if changed == 1:
            self.db.execute(
                "UPDATE tool_executions SET status='expired',error=?,completed_at=CURRENT_TIMESTAMP "
                "WHERE id=(SELECT execution_id FROM tool_approvals WHERE id=? AND tenant_id=?) "
                "AND status='waiting_approval'",
                ("Approval wait ended before a decision", approval_id, self.tenant_id),
            )
        return changed == 1

    def _abort_wait(self, approval_id: str, reason: str) -> None:
        """The waiter is ending: never leave a decidable approval behind."""
        try:
            self._expire(approval_id)
            self.db.execute(
                "UPDATE tool_executions SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP "
                "WHERE id=(SELECT execution_id FROM tool_approvals WHERE id=? AND tenant_id=?) "
                "AND status IN ('waiting_approval','approved')",
                (reason[:1000], approval_id, self.tenant_id),
            )
            self.db.execute(
                "UPDATE agent_runs SET status='failed',error=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND tenant_id=? AND status='waiting_approval'",
                (reason[:1000], self.run_id, self.tenant_id),
            )
            self.db.commit()
        except Exception:
            try:
                self.db.rollback()
            except Exception:
                pass

    def _binding_matches(self, approval_id: str, step_id: str, tool_id: str,
                         tool_name: str, arguments: dict[str, Any]) -> bool:
        row = self.db.execute(
            "SELECT e.run_id,e.step_id,e.tool_name,e.tool_id,e.tenant_id,a.arguments_sha256 "
            "FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id "
            "WHERE a.id=? AND a.tenant_id=? AND a.status='approved'",
            (approval_id, self.tenant_id),
        ).fetchone()
        if row is None:
            return False
        if str(row["run_id"] or "") != str(self.run_id):
            return False
        if str(row["step_id"] or "") != str(step_id):
            return False
        if str(row["tool_id"] or "") != str(tool_id):
            return False
        if str(row["tool_name"] or "") != str(tool_name):
            return False
        expected = snapshot_digest(
            self.tenant_id, self.identity.get("user_id", ""), self.identity.get("agent_id", ""),
            tool_id, tool_name, arguments,
        )
        return bool(row["arguments_sha256"]) and str(row["arguments_sha256"]) == expected

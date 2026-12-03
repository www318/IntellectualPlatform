from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from services.approval_workflow.activities import finish_approval, resume_agent_run


@dataclass
class ApprovalRequest:
    approval_id: str
    tenant_id: str
    execution_id: str
    arguments_sha256: str
    timeout_seconds: int = 86400


@workflow.defn
class ApprovalWorkflow:
    @workflow.init
    def __init__(self, request: ApprovalRequest) -> None:
        self._decision: str | None = None
        self._arguments_sha256 = request.arguments_sha256
        self._approver_user_id = ""
        self._reason = ""

    @workflow.run
    async def run(self, request: ApprovalRequest) -> str:
        try:
            await workflow.wait_condition(lambda: self._decision is not None, timeout=request.timeout_seconds)
        except asyncio.TimeoutError:
            self._decision = "EXPIRED"
        result = await workflow.execute_activity(
            finish_approval,
            args=[request.__dict__, self._decision or "EXPIRED", self._approver_user_id, self._reason],
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=RetryPolicy(maximum_attempts=1),
        )
        if result == "COMPLETED":
            # 审批只放行被卡住的那一步；续跑交给运行循环，逐步骤重新过审批门。
            await workflow.execute_activity(
                resume_agent_run,
                args=[request.__dict__],
                start_to_close_timeout=timedelta(seconds=60),
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        return result

    @workflow.signal
    def decide(self, decision: str, arguments_sha256: str, approver_user_id: str, reason: str = "") -> None:
        if self._decision is not None or decision not in {"APPROVED", "REJECTED"}:
            return
        if arguments_sha256 != self._arguments_sha256:
            return
        self._decision = decision
        self._approver_user_id = approver_user_id
        self._reason = (reason or "")[:500]

    @workflow.query
    def status(self) -> str:
        return self._decision or "WAITING_APPROVAL"

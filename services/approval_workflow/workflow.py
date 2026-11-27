from __future__ import annotations

import asyncio
from dataclasses import dataclass

from temporalio import workflow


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

    @workflow.run
    async def run(self, request: ApprovalRequest) -> str:
        try:
            await workflow.wait_condition(lambda: self._decision is not None, timeout=request.timeout_seconds)
        except asyncio.TimeoutError:
            return "EXPIRED"
        return self._decision or "EXPIRED"

    @workflow.signal
    def decide(self, decision: str, arguments_sha256: str) -> None:
        if self._decision is not None or decision not in {"APPROVED", "REJECTED"}:
            return
        if arguments_sha256 != self._arguments_sha256:
            return
        self._decision = decision

    @workflow.query
    def status(self) -> str:
        return self._decision or "WAITING_APPROVAL"

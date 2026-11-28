"""Start the Temporal approval workflow for a recorded approval.

Both the MCP JSON-RPC path and the Agent chat path create ``tool_approvals``
rows; whoever creates one must also start the workflow that owns the decision,
otherwise the decision endpoint has nothing to signal.
"""
from __future__ import annotations

import os


async def start_approval_workflow(
    approval_id: str,
    tenant_id: str,
    execution_id: str,
    arguments_sha256: str,
    timeout_seconds: int = 600,
) -> str | None:
    """Start ``ApprovalWorkflow``; returns ``None`` when Temporal is not configured."""
    address = os.getenv("IPX_TEMPORAL_ADDRESS", "").strip()
    if not address:
        return None
    from temporalio.client import Client

    from services.approval_workflow.workflow import ApprovalRequest, ApprovalWorkflow

    workflow_id = f"ipx-approval-{approval_id}"
    client = await Client.connect(address)
    await client.start_workflow(
        ApprovalWorkflow.run,
        ApprovalRequest(str(approval_id), str(tenant_id), str(execution_id), str(arguments_sha256), int(timeout_seconds)),
        id=workflow_id,
        task_queue=os.getenv("IPX_TEMPORAL_TASK_QUEUE", "ipx-approvals"),
    )
    return workflow_id

"""Local operator CLI for exercising a durable approval workflow.

The CLI is intentionally not exposed as an HTTP approval endpoint. Authorization
for real decisions belongs to the authenticated Java/API management layer.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os

from temporalio.client import Client

from services.approval_workflow.workflow import ApprovalRequest, ApprovalWorkflow


async def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    start = sub.add_parser("start")
    for name in ("approval_id", "tenant_id", "execution_id", "arguments_json"):
        start.add_argument(name)
    start.add_argument("--timeout-seconds", type=int, default=86400)
    decide = sub.add_parser("decide")
    decide.add_argument("approval_id")
    decide.add_argument("decision", choices=["APPROVED", "REJECTED"])
    decide.add_argument("arguments_json")
    decide.add_argument("approver_user_id")
    decide.add_argument("--reason", default="")
    args = parser.parse_args()
    client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "localhost:7233"))
    digest = hashlib.sha256(json.dumps(json.loads(args.arguments_json), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if args.action == "start":
        request = ApprovalRequest(args.approval_id, args.tenant_id, args.execution_id, digest, args.timeout_seconds)
        await client.start_workflow(ApprovalWorkflow.run, request, id=f"ipx-approval-{args.approval_id}", task_queue=os.getenv("IPX_TEMPORAL_TASK_QUEUE", "ipx-approvals"))
        print(f"started ipx-approval-{args.approval_id}")
    else:
        await client.get_workflow_handle(f"ipx-approval-{args.approval_id}").signal(ApprovalWorkflow.decide, args=[args.decision, digest, args.approver_user_id, args.reason])
        print(f"signaled ipx-approval-{args.approval_id}")


if __name__ == "__main__":
    asyncio.run(main())

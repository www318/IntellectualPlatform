from __future__ import annotations

import asyncio
import logging
import os

from temporalio.client import Client
from temporalio.worker import Worker

from services.approval_workflow.agent_workflow import AgentRunWorkflow, execute_agent_activity
from services.approval_workflow.child_agent_workflow import (
    ChildAgentWorkflow,
    execute_delegated_child_activity,
)
from services.approval_workflow.parent_agent_workflow import (
    ParentAgentWorkflow,
    aggregate_children_activity,
    build_delegation_plan_activity,
    finalize_parent_activity,
    reserve_child_run_activity,
)
from services.api.secrets import validate_startup


async def main() -> None:
    # execute_agent_run 用 IPX_INTERNAL_HMAC_SECRET 给 MCP 调用签名。放在
    # Temporal 重连循环之前：strict 模式下缺密钥直接退出，而不是重试 60 次。
    validate_startup(required=("IPX_INTERNAL_HMAC_SECRET",))
    client = None
    for attempt in range(60):
        try:
            client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
            break
        except Exception:
            logging.warning("Temporal is not ready; Agent worker retry %d/60", attempt + 1)
            await asyncio.sleep(2)
    if client is None:
        raise RuntimeError("Temporal did not become ready within two minutes")
    await Worker(
        client, task_queue=os.getenv("IPX_AGENT_TASK_QUEUE", "ipx-agent-runs"),
        workflows=[
            AgentRunWorkflow,
            ParentAgentWorkflow,
            ChildAgentWorkflow,
        ],
        activities=[
            execute_agent_activity,
            execute_delegated_child_activity,
            build_delegation_plan_activity,
            aggregate_children_activity,
            finalize_parent_activity,
            reserve_child_run_activity,
        ],
    ).run()


if __name__ == "__main__":
    asyncio.run(main())

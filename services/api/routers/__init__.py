"""HTTP routers of the IPX API, split by business capability.

The registration order matches the order the routes were declared in when they
all lived in ``services/api/main.py``; path matching does not depend on it, but
keeping it stable makes the split a pure move.
"""
from __future__ import annotations

from fastapi import APIRouter

from services.api.routers import agent, artifacts, auth, autonomy, collaboration, context, data_sources, delegation, evaluation, feishu, knowledge, learning, mcp, memory, oauth, skills, team, tool_contracts, workflow, workspace
from services.team.engine import temporal_enabled


def _collaboration_router() -> APIRouter:
    """按引擎选择协作路由：两条路径同契约，只是状态持有者不同。

    Temporal 版按需导入，默认的数据库模式不会把工作流客户端拉进 API 进程。
    """
    if temporal_enabled():
        from services.api.routers import collaboration_temporal

        return collaboration_temporal.router
    return collaboration.router


ROUTERS = (
    workflow.router,
    auth.router,
    knowledge.router,
    agent.router,
    mcp.router,
    feishu.router,
    data_sources.router,
    oauth.router,
    context.router,
    skills.router,
    memory.router,
    learning.router,
    autonomy.router,
    delegation.router,
    team.router,
    _collaboration_router(),
    evaluation.router,
    tool_contracts.router,
    workspace.router,
    artifacts.router,
)

__all__ = ["ROUTERS"]

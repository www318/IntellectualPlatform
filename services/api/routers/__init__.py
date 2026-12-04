"""HTTP routers of the IPX API, split by business capability.

The registration order matches the order the routes were declared in when they
all lived in ``services/api/main.py``; path matching does not depend on it, but
keeping it stable makes the split a pure move.
"""
from __future__ import annotations

from fastapi import APIRouter

from services.api.routers import a2a, a2a_identity, a2a_trust, agent, agent_stream, artifacts, auth, autonomy, capabilities, change_review_sessions, change_reviews, code_review, collaboration, context, costs, data_sources, delegation, devices, evaluation, feishu, guidance, harness, harnesses, inbox, intelligence, knowledge, knowledge_graph, layout_gallery, learning, mcp, memory, memory_governance, memory_knowledge, model_providers, oauth, phone, plugin_marketplace, plugins, projects, push, runs, skills, task_control, tasks, team, templates, tool_contracts, traces, workflow, workspace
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
    projects.router,
    tasks.router,
    runs.router,
    task_control.router,
    traces.router,
    inbox.router,
    push.router,
    harnesses.router,
    model_providers.router,
    costs.router,
    knowledge.router,
    agent.router,
    agent_stream.router,
    capabilities.router,
    harness.router,
    mcp.router,
    feishu.router,
    data_sources.router,
    oauth.router,
    context.router,
    knowledge_graph.router,
    skills.router,
    guidance.router,
    memory.router,
    memory_governance.router,
    memory_knowledge.router,
    learning.router,
    autonomy.router,
    delegation.router,
    team.router,
    _collaboration_router(),
    evaluation.router,
    tool_contracts.router,
    workspace.router,
    code_review.router,
    change_reviews.router,
    change_review_sessions.router,
    artifacts.router,
    devices.router,
    phone.router,
    templates.router,
    layout_gallery.router,
    plugins.router,
    plugin_marketplace.router,
    intelligence.router,
    a2a.router,
    a2a_identity.router,
    a2a_trust.router,
)

__all__ = ["ROUTERS"]

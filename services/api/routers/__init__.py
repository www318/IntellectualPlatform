"""HTTP routers of the IPX API, split by business capability.

The registration order matches the order the routes were declared in when they
all lived in ``services/api/main.py``; path matching does not depend on it, but
keeping it stable makes the split a pure move.
"""
from __future__ import annotations

from services.api.routers import agent, auth, feishu, knowledge, mcp, workflow

ROUTERS = (
    workflow.router,
    auth.router,
    knowledge.router,
    agent.router,
    mcp.router,
    feishu.router,
)

__all__ = ["ROUTERS"]

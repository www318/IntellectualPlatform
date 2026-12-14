"""Agent run 包（见 ``docs/engineering/agent-run-split-plan.md``）。

PR 1 只做搬迁：``execute_agent_run`` 与它的模块级辅助函数搬到这里，
``services.api.routers.agent`` 保留原有导入路径。
"""
from __future__ import annotations

from services.agent_runtime.run.execute import execute_agent_run

__all__ = ["execute_agent_run"]

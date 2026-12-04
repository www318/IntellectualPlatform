"""Acme Cost Guard：估算并封顶单次运行的模型开销。

演示 IPX Python SDK 的三个面：

* ``@app.tool`` —— 可被 Agent 直接调用的工具（估算成本 / 查预算 / 查凭据状态）；
* ``@app.hook`` —— 动态 deny 裁决：估算成本超过配置预算即阻断（仅经
  ``plugin.invoke_hook`` 求值，不进清单）；
* ``app.add_hook`` —— 声明式 observe，进清单由 L1 消费。

运行：``IPX_PLUGIN_SOCKET=... python main.py``（宿主经 ProcessRuntime 拉起）。
"""
from __future__ import annotations

import sys
from pathlib import Path

def _bootstrap_sdk() -> None:
    """从源码树运行时把仓库根加进 sys.path；部署环境由 PYTHONPATH 提供。"""
    try:
        import packages.plugin_sdk  # noqa: F401

        return
    except ImportError:
        pass
    for parent in Path(__file__).resolve().parents:
        if (parent / "packages" / "plugin_sdk" / "__init__.py").exists():
            sys.path.insert(0, str(parent))
            return


_bootstrap_sdk()

from packages.plugin_sdk import PluginApp  # noqa: E402

#: 每 100 万 token 的 (输入, 输出) 美元价目（示例数据）。
PRICING = {
    "acme-large": (3.0, 15.0),
    "acme-mini": (0.15, 0.60),
}
DEFAULT_PRICE = (1.0, 2.0)

app = PluginApp(
    key="acme.cost-guard",
    name="Acme Cost Guard",
    version="1.0.0",
    description="Estimate and cap per-run model spend",
    entrypoint=("python", "main.py"),
    permissions=("tool:read", "tool:execute"),
    config_schema={
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "budget": {"type": "number", "minimum": 0},
            "currency": {"type": "string"},
            "api_token": {"type": "object"},
        },
        "required": ["budget"],
    },
    network="none",
)

# 声明式 hook：进清单，L1 在 pre_invoke 观测（不改变判定）。
app.add_hook(
    "tool.pre_invoke", effect="observe", tool="*",
    message="cost guard observing",
)


@app.tool(
    "estimate",
    description="estimate the USD cost of a model call",
    input_schema={
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "model": {"type": "string"},
            "prompt_tokens": {"type": "integer", "minimum": 0},
            "completion_tokens": {"type": "integer", "minimum": 0},
        },
        "required": ["model", "prompt_tokens", "completion_tokens"],
    },
)
def estimate(arguments: dict) -> dict:
    model = str(arguments["model"])
    price_in, price_out = PRICING.get(model, DEFAULT_PRICE)
    cost = (
        int(arguments["prompt_tokens"]) * price_in
        + int(arguments["completion_tokens"]) * price_out
    ) / 1_000_000
    return {
        "model": model,
        "estimated_cost_usd": round(cost, 6),
        "currency": app.config.get("currency", "USD"),
    }


@app.tool(
    "remaining_budget",
    description="report the configured budget and what is left",
    input_schema={
        "type": "object",
        "additionalProperties": False,
        "properties": {},
    },
)
def remaining_budget(arguments: dict) -> dict:
    budget = float(app.config.get("budget", 0) or 0)
    spent = float(app.config.get("spent_this_run", 0) or 0)
    return {
        "budget": budget,
        "spent": spent,
        "remaining": round(max(budget - spent, 0.0), 6),
        "currency": app.config.get("currency", "USD"),
    }


@app.tool(
    "auth_status",
    description="report whether the API token secret is available",
    input_schema={
        "type": "object",
        "additionalProperties": False,
        "properties": {},
    },
)
def auth_status(arguments: dict) -> dict:
    token = app.secret("ACME_API_TOKEN")
    return {
        "token_configured": bool(token),
        # 只回布尔，绝不出 secret 本身。
        "token_length": len(token),
    }


@app.hook(
    "tool.pre_invoke", tool="*", effect="deny",
    message="estimated cost exceeds the configured budget",
)
def budget_guard(payload: dict):
    """估算成本超过预算 → deny；未配置预算或未超限 → 放行。"""
    budget = app.config.get("budget")
    if budget is None:
        return False
    estimated = float(payload.get("estimated_cost", 0) or 0)
    return estimated > float(budget)


if __name__ == "__main__":
    app.serve()

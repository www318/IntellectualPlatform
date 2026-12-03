"""Budget enforcement in front of model calls.

A budget used to be configuration only: it was stored and displayed, but no
execution path read it, so "reaching the budget" never stopped anything. This
module computes what each budget has consumed in its current period and refuses
model calls when a budget whose policy says so is exhausted.

Policies are explicit per budget:

``warn``
    Record the warning, never block. This is the default so adding a budget does
    not change the behaviour of an existing tenant.
``pause``
    Refuse new model calls until the budget is raised or its period resets.
``approval``
    Refuse and make clear that an administrator must decide first.

One honest limitation: a ``cost`` budget can only see priced usage. If a model
has no price, its usage is recorded but the spend stays understated — the
``/api/costs/integrity`` report exists so that gap is visible instead of
silently making the budget look healthier than it is.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("ipx.model_gateway.budget")

#: ``date_trunc`` unit for each supported budget period. Whitelisted because the
#: unit is interpolated into SQL.
PERIOD_TRUNC = {
    "daily": "day",
    "weekly": "week",
    "monthly": "month",
    "quarterly": "quarter",
    "yearly": "year",
}


class BudgetExceeded(RuntimeError):
    """Raised instead of making a model call an exhausted budget forbids."""

    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state
        spent = _format_amount(state["spent"], state)
        limit = _format_amount(state["limit_amount"], state)
        if state["policy"] == "approval":
            message = (
                f"预算已用尽（{state['period']}）：{spent} / {limit}。"
                "该预算要求管理员审批提高额度后才能继续模型调用。"
            )
        else:
            message = (
                f"预算已用尽（{state['period']}）：{spent} / {limit}。"
                "该预算策略已暂停新的模型调用，请提高预算或等待下个周期。"
            )
        super().__init__(message)


def _format_amount(value: float, state: dict[str, Any]) -> str:
    if str(state["budget_type"]) == "tokens":
        return f"{value:,.0f} tokens"
    return f"{value:,.4f} {state['currency']}"


def _trunc_unit(period: str) -> str:
    return PERIOD_TRUNC.get(str(period), "month")


def _spend(db, tenant_id: str, budget) -> float:
    """Amount or tokens this budget consumed in its current period."""
    unit = _trunc_unit(str(budget["period"]))
    project_id = budget["project_id"]
    if str(budget["budget_type"]) == "tokens":
        if project_id:
            row = db.execute(
                "SELECT COALESCE(SUM(m.prompt_tokens + m.completion_tokens), 0) AS spent "
                "FROM model_usage m "
                "JOIN execution_runs r ON r.id=m.run_id AND r.tenant_id=m.tenant_id "
                "WHERE m.tenant_id=? AND r.project_id=? AND m.created_at >= date_trunc(?, now())",
                (tenant_id, project_id, unit),
            ).fetchone()
        else:
            row = db.execute(
                "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS spent "
                "FROM model_usage WHERE tenant_id=? AND created_at >= date_trunc(?, now())",
                (tenant_id, unit),
            ).fetchone()
    elif project_id:
        row = db.execute(
            "SELECT COALESCE(SUM(c.amount), 0) AS spent FROM cost_entries c "
            "JOIN execution_runs r ON r.id=c.execution_id AND r.tenant_id=c.tenant_id "
            "WHERE c.tenant_id=? AND r.project_id=? AND c.currency=? "
            "AND c.created_at >= date_trunc(?, now())",
            (tenant_id, project_id, budget["currency"], unit),
        ).fetchone()
    else:
        row = db.execute(
            "SELECT COALESCE(SUM(amount), 0) AS spent FROM cost_entries "
            "WHERE tenant_id=? AND currency=? AND created_at >= date_trunc(?, now())",
            (tenant_id, budget["currency"], unit),
        ).fetchone()
    return float(row["spent"] or 0)


def budget_states(db, tenant_id: str) -> list[dict[str, Any]]:
    """Every budget of the tenant with its current consumption and state.

    ``state`` is ``ok``, ``warning`` (past the threshold), ``exceeded`` or
    ``inactive`` (the budget itself is paused/closed). It is derived, never
    stored, so it can never disagree with the ledger.
    """
    rows = db.execute(
        "SELECT id,project_id,budget_type,limit_amount,currency,period,"
        "warning_threshold,status,policy "
        "FROM budgets WHERE tenant_id=? ORDER BY created_at",
        (tenant_id,),
    ).fetchall()
    states: list[dict[str, Any]] = []
    for row in rows:
        limit = float(row["limit_amount"] or 0)
        status = str(row["status"] or "active")
        spent = _spend(db, tenant_id, row) if status == "active" else 0.0
        ratio = spent / limit if limit > 0 else 0.0
        threshold = float(row["warning_threshold"] or 0.8)
        if status != "active":
            state = "inactive"
        elif ratio >= 1:
            state = "exceeded"
        elif ratio >= threshold:
            state = "warning"
        else:
            state = "ok"
        states.append({
            "id": str(row["id"]),
            "project_id": str(row["project_id"]) if row["project_id"] else None,
            "budget_type": row["budget_type"],
            "limit_amount": limit,
            "currency": row["currency"],
            "period": row["period"],
            "warning_threshold": threshold,
            "status": status,
            "policy": row["policy"],
            "spent": spent,
            "ratio": round(ratio, 6),
            "state": state,
        })
    return states


def project_for_run(db, tenant_id: str, run_id: str | None) -> str | None:
    if not run_id:
        return None
    row = db.execute(
        "SELECT project_id FROM execution_runs WHERE tenant_id=? AND id=?",
        (tenant_id, run_id),
    ).fetchone()
    return str(row["project_id"]) if row and row["project_id"] else None


def check_budget(db, tenant_id: str, *, run_id: str | None = None) -> None:
    """Refuse the next model call when an active budget forbids it.

    Raises :class:`BudgetExceeded` for ``pause``/``approval`` budgets whose
    current-period spend reached the limit. ``warn`` budgets only log.
    """
    if not tenant_id:
        return
    if db is None:
        # 没有数据库连接就没有预算账本可读（例如独立调用 stream_answer 的工具
        # 或测试夹具）；预算在真实运行里总是有连接可用。
        return
    project_id = project_for_run(db, tenant_id, run_id)
    for state in budget_states(db, tenant_id):
        if state["status"] != "active":
            continue
        # A project budget only governs that project's runs; a run without a
        # project is governed by tenant-wide budgets alone.
        if state["project_id"] not in (None, project_id):
            continue
        if state["state"] == "exceeded":
            if state["policy"] in {"pause", "approval"}:
                raise BudgetExceeded(state)
            logger.warning(
                "budget %s exceeded (%s) but policy=warn; allowing the call",
                state["id"], state["period"],
            )
        elif state["state"] == "warning":
            logger.warning(
                "budget %s reached %.0f%% of its %s limit",
                state["id"], state["ratio"] * 100, state["period"],
            )

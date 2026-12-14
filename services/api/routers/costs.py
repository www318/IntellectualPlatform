"""Model price catalog, budgets and cost ledger queries.

Pricing is versioned and immutable-in-effect: history pins the ``price_id`` it
used. Budgets are tenant or project scoped. The cost endpoints read the ledger
written by :mod:`services.api.cost_ledger`; nothing here fabricates usage.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, db_datetime, require_admin
from services.api.routers.models import BudgetRequest, BudgetUpdateRequest, ModelPriceRequest
from services.api.security import current_user
from services.model_gateway.budget import budget_states

router = APIRouter()


# --- response models -------------------------------------------------------
# FastAPI's default for a handler returning a plain dict is an empty schema,
# so the TypeScript client generated from the OpenAPI snapshot gets no type.
# extra="allow" + response_model_exclude_unset keeps the wire format exactly as
# before (keys appear only when the handler produced them) while publishing the
# fields below.


class ModelPrice(BaseModel):
    """One price version (the shape of ``_price()``)."""

    model_config = ConfigDict(extra="allow")

    id: str
    provider: str
    model: str
    price_version: int
    currency: str
    input_price_per_million: float
    output_price_per_million: float
    cached_input_price_per_million: float
    cache_write_price_per_million: float
    effective_from: str | None = None
    effective_to: str | None = None
    created_at: str | None = None


class Budget(BaseModel):
    """A budget with its derived spend state (absent until one exists)."""

    model_config = ConfigDict(extra="allow")

    id: str
    project_id: str | None = None
    budget_type: str
    limit_amount: float
    currency: str
    period: str
    warning_threshold: float
    status: str
    policy: Any = None
    created_at: str | None = None
    updated_at: str | None = None
    spent: float | None = None
    ratio: float | None = None
    state: str | None = None


class CostEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    execution_id: str | None = None
    agent_run_id: str | None = None
    usage_record_id: str | None = None
    price_id: str | None = None
    cost_type: str
    quantity: float
    unit_price: float
    amount: float
    currency: str
    calculation_status: str
    created_at: str | None = None


class MissingPrice(BaseModel):
    provider: str
    model: str
    calls: int


class CostIntegrity(BaseModel):
    days: int
    state: str
    complete: bool
    usage_calls: int
    usage_priced: int
    usage_unpriced: int
    pricing_errors: int
    usage_unmetered: int
    cost_entries: int
    amount_total: float
    amount_estimated: float
    amount_actual: float
    missing_prices: list[MissingPrice]


class CostSummaryItem(BaseModel):
    key: str
    amount: float
    entries: int


class ToolCostItem(BaseModel):
    tool: str
    calls: int
    amount_usd: float
    unpriced_calls: int


class ToolCostRecorded(BaseModel):
    execution_id: str
    amount_usd: float


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.isoformat()
    return str(value)


def _price(row) -> dict:
    return {
        "id": row["id"],
        "provider": row["provider"],
        "model": row["model"],
        "price_version": int(row["price_version"]),
        "currency": row["currency"],
        "input_price_per_million": float(row["input_price_per_million"] or 0),
        "output_price_per_million": float(row["output_price_per_million"] or 0),
        "cached_input_price_per_million": float(row["cached_input_price_per_million"] or 0),
        "cache_write_price_per_million": float(row["cache_write_price_per_million"] or 0),
        "effective_from": _iso(row["effective_from"]),
        "effective_to": _iso(row["effective_to"]),
        "created_at": _iso(row["created_at"]),
    }


def _budget(row) -> dict:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "budget_type": row["budget_type"],
        "limit_amount": float(row["limit_amount"] or 0),
        "currency": row["currency"],
        "period": row["period"],
        "warning_threshold": float(row["warning_threshold"] or 0),
        "status": row["status"],
        "policy": row["policy"],
        "created_at": _iso(row["created_at"]),
        "updated_at": _iso(row["updated_at"]),
    }


@router.get("/api/model-prices", response_model=list[ModelPrice], response_model_exclude_unset=True)
def list_model_prices(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT * FROM model_prices WHERE tenant_id=? ORDER BY provider, model, price_version DESC",
        (auth["tenant"],),
    ).fetchall()
    return [_price(row) for row in rows]


@router.post("/api/model-prices", status_code=201, response_model=ModelPrice, response_model_exclude_unset=True)
def create_model_price(body: ModelPriceRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    price_id = str(uuid.uuid4())
    effective_from = body.effective_from if body.effective_from is not None else datetime.now(UTC)
    try:
        db.execute(
            "INSERT INTO model_prices"
            "(id,tenant_id,provider,model,price_version,currency,"
            "input_price_per_million,output_price_per_million,"
            "cached_input_price_per_million,cache_write_price_per_million,"
            "effective_from,effective_to,created_by) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                price_id, auth["tenant"], body.provider.strip(), body.model.strip(),
                body.price_version, body.currency.upper(),
                body.input_price_per_million, body.output_price_per_million,
                body.cached_input_price_per_million, body.cache_write_price_per_million,
                effective_from, body.effective_to, auth["sub"],
            ),
        )
    except Exception as error:
        db.rollback()
        if is_integrity_error(error):
            raise HTTPException(409, "A price with this provider/model/version already exists") from None
        raise
    audit(db, auth, "model_price.create", "model_price", price_id, {"model": body.model})
    db.commit()
    row = db.execute(
        "SELECT * FROM model_prices WHERE id=? AND tenant_id=?", (price_id, auth["tenant"])
    ).fetchone()
    return _price(row)


@router.get("/api/budgets", response_model=list[Budget], response_model_exclude_unset=True)
def list_budgets(auth=Depends(current_user), db=Depends(get_db)):
    """Budgets with their derived spend and state.

    ``spent``/``ratio``/``state`` are computed from the ledger on read, so a
    budget can never report a figure that disagrees with the cost entries it is
    supposed to govern.
    """
    rows = db.execute(
        "SELECT * FROM budgets WHERE tenant_id=? ORDER BY created_at DESC", (auth["tenant"],)
    ).fetchall()
    states = {state["id"]: state for state in budget_states(db, auth["tenant"])}
    result = []
    for row in rows:
        item = _budget(row)
        state = states.get(item["id"])
        if state:
            item.update({"spent": state["spent"], "ratio": state["ratio"], "state": state["state"]})
        result.append(item)
    return result


def _budget_with_state(db, tenant_id: str, row) -> dict:
    item = _budget(row)
    for state in budget_states(db, tenant_id):
        if state["id"] == item["id"]:
            item.update({"spent": state["spent"], "ratio": state["ratio"], "state": state["state"]})
            break
    return item


@router.post("/api/budgets", status_code=201, response_model=Budget, response_model_exclude_unset=True)
def create_budget(body: BudgetRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    if body.project_id:
        project = db.execute(
            "SELECT id FROM projects WHERE id=? AND tenant_id=?",
            (body.project_id, auth["tenant"]),
        ).fetchone()
        if not project:
            raise HTTPException(404, "Project not found")
    budget_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO budgets"
        "(id,tenant_id,project_id,budget_type,limit_amount,currency,period,warning_threshold,"
        "policy,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            budget_id, auth["tenant"], body.project_id, body.budget_type,
            body.limit_amount, body.currency.upper(), body.period, body.warning_threshold,
            body.policy, auth["sub"],
        ),
    )
    audit(db, auth, "budget.create", "budget", budget_id, {"project_id": body.project_id})
    db.commit()
    row = db.execute("SELECT * FROM budgets WHERE id=? AND tenant_id=?", (budget_id, auth["tenant"])).fetchone()
    return _budget_with_state(db, auth["tenant"], row)


@router.patch("/api/budgets/{budget_id}", response_model=Budget, response_model_exclude_unset=True)
def update_budget(budget_id: str, body: BudgetUpdateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    row = db.execute(
        "SELECT * FROM budgets WHERE id=? AND tenant_id=?", (budget_id, auth["tenant"])
    ).fetchone()
    if not row:
        raise HTTPException(404, "Budget not found")
    provided = body.model_dump(exclude_unset=True)
    assignments, values = [], []
    for field in ("limit_amount", "warning_threshold", "period", "status", "policy"):
        if field in provided and provided[field] is not None:
            assignments.append(f"{field}=?")
            values.append(provided[field])
    if not assignments:
        return _budget_with_state(db, auth["tenant"], row)
    values.extend([budget_id, auth["tenant"]])
    db.execute(
        "UPDATE budgets SET " + ", ".join(assignments) + ", updated_at=now() WHERE id=? AND tenant_id=?",
        tuple(values),
    )
    audit(db, auth, "budget.update", "budget", budget_id, {"fields": sorted(provided)})
    db.commit()
    row = db.execute("SELECT * FROM budgets WHERE id=? AND tenant_id=?", (budget_id, auth["tenant"])).fetchone()
    return _budget_with_state(db, auth["tenant"], row)


@router.get("/api/costs", response_model=list[CostEntry], response_model_exclude_unset=True)
def list_costs(
    execution_id: str | None = Query(default=None),
    project_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Cost entries, optionally filtered by execution or project (via run index)."""
    clauses = ["c.tenant_id=?"]
    values: list[object] = [auth["tenant"]]
    if execution_id:
        clauses.append("c.execution_id=?")
        values.append(execution_id)
    if project_id:
        clauses.append("r.project_id=?")
        values.append(project_id)
    values.append(limit)
    rows = db.execute(
        "SELECT c.* FROM cost_entries c "
        "LEFT JOIN execution_runs r ON r.id=c.execution_id AND r.tenant_id=c.tenant_id "
        "WHERE " + " AND ".join(clauses) + " ORDER BY c.created_at DESC LIMIT ?",
        tuple(values),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "execution_id": row["execution_id"],
            "agent_run_id": row["agent_run_id"],
            "usage_record_id": row["usage_record_id"],
            "price_id": row["price_id"],
            "cost_type": row["cost_type"],
            "quantity": float(row["quantity"] or 0),
            "unit_price": float(row["unit_price"] or 0),
            "amount": float(row["amount"] or 0),
            "currency": row["currency"],
            "calculation_status": row["calculation_status"],
            "created_at": _iso(row["created_at"]),
        }
        for row in rows
    ]


@router.get("/api/costs/integrity", response_model=CostIntegrity, response_model_exclude_unset=True)
def cost_integrity(
    days: int = Query(default=7, ge=1, le=90),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """How complete the cost ledger is for this tenant.

    Amounts are only trustworthy when every call could be priced and metered.
    This report names the gaps — unpriced calls, pricing failures, calls the
    provider reported no tokens for, and estimated vs actual amounts — so the
    cost screens can stop presenting a partial ledger as authoritative.
    """
    require_admin(db, auth)
    since = db_datetime(datetime.now(UTC) - timedelta(days=days))
    usage = db.execute(
        "SELECT COUNT(*) AS calls,"
        "COALESCE(SUM(CASE WHEN cost_status='priced' THEN 1 ELSE 0 END),0) AS priced,"
        "COALESCE(SUM(CASE WHEN cost_status='unpriced' THEN 1 ELSE 0 END),0) AS unpriced,"
        "COALESCE(SUM(CASE WHEN cost_status='error' THEN 1 ELSE 0 END),0) AS pricing_errors,"
        "COALESCE(SUM(CASE WHEN status='ok' AND prompt_tokens=0 AND completion_tokens=0 "
        "THEN 1 ELSE 0 END),0) AS unmetered "
        "FROM model_usage WHERE tenant_id=? AND created_at >= ?",
        (auth["tenant"], since),
    ).fetchone()
    entries = db.execute(
        "SELECT COUNT(*) AS entries,"
        "COALESCE(SUM(amount),0) AS amount_total,"
        "COALESCE(SUM(CASE WHEN calculation_status='estimated' THEN amount ELSE 0 END),0) AS amount_estimated,"
        "COALESCE(SUM(CASE WHEN calculation_status='actual' THEN amount ELSE 0 END),0) AS amount_actual "
        "FROM cost_entries WHERE tenant_id=? AND created_at >= ?",
        (auth["tenant"], since),
    ).fetchone()
    missing = db.execute(
        "SELECT provider,model,COUNT(*) AS calls FROM model_usage "
        "WHERE tenant_id=? AND created_at >= ? AND cost_status IN ('unpriced','error') "
        "GROUP BY provider,model ORDER BY calls DESC LIMIT 10",
        (auth["tenant"], since),
    ).fetchall()
    calls = int(usage["calls"] or 0)
    unpriced = int(usage["unpriced"] or 0)
    pricing_errors = int(usage["pricing_errors"] or 0)
    unmetered = int(usage["unmetered"] or 0)
    if calls == 0:
        state = "empty"
    elif unpriced or pricing_errors or unmetered:
        state = "partial"
    else:
        state = "complete"
    return {
        "days": days,
        "state": state,
        "complete": state == "complete",
        "usage_calls": calls,
        "usage_priced": int(usage["priced"] or 0),
        "usage_unpriced": unpriced,
        "pricing_errors": pricing_errors,
        "usage_unmetered": unmetered,
        "cost_entries": int(entries["entries"] or 0),
        "amount_total": float(entries["amount_total"] or 0),
        "amount_estimated": float(entries["amount_estimated"] or 0),
        "amount_actual": float(entries["amount_actual"] or 0),
        "missing_prices": [
            {"provider": row["provider"], "model": row["model"], "calls": int(row["calls"])}
            for row in missing
        ],
    }


@router.get("/api/costs/summary", response_model=list[CostSummaryItem], response_model_exclude_unset=True)
def cost_summary(
    group_by: str = Query(default="project", pattern="^(project|model|execution)$"),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """Aggregated cost. ``project`` uses the run index; ``model`` uses the usage row."""
    if group_by == "model":
        rows = db.execute(
            "SELECT m.model AS key, COALESCE(SUM(c.amount),0) AS amount, COUNT(c.id) AS entries "
            "FROM cost_entries c JOIN model_usage m ON m.id=c.usage_record_id AND m.tenant_id=c.tenant_id "
            "WHERE c.tenant_id=? GROUP BY m.model ORDER BY amount DESC",
            (auth["tenant"],),
        ).fetchall()
    elif group_by == "execution":
        rows = db.execute(
            "SELECT COALESCE(c.execution_id::text, 'unattributed') AS key, "
            "SUM(c.amount) AS amount, COUNT(c.id) AS entries "
            "FROM cost_entries c WHERE c.tenant_id=? GROUP BY c.execution_id ORDER BY amount DESC",
            (auth["tenant"],),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT COALESCE(r.project_id, '00000000-0000-0000-0000-000000000000') AS key, "
            "COALESCE(SUM(c.amount),0) AS amount, COUNT(c.id) AS entries "
            "FROM cost_entries c LEFT JOIN execution_runs r ON r.id=c.execution_id AND r.tenant_id=c.tenant_id "
            "WHERE c.tenant_id=? GROUP BY r.project_id ORDER BY amount DESC",
            (auth["tenant"],),
        ).fetchall()
    return [
        {"key": str(row["key"]), "amount": float(row["amount"] or 0), "entries": int(row["entries"] or 0)}
        for row in rows
    ]


@router.get("/api/costs/tools", response_model=list[ToolCostItem], response_model_exclude_unset=True)
def tool_cost_summary(
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """工具执行成本汇总（G22）：第三方服务费按 tool_executions.cost_usd 记账。

    模型 Token 成本在 model_usage/cost_entries；工具与外部服务费用是独立科目，
    ``unpriced`` 是尚未拿到账单的调用次数。
    """
    rows = db.execute(
        "SELECT tool_name, COUNT(*) AS calls, COALESCE(SUM(cost_usd),0) AS amount, "
        "SUM(CASE WHEN cost_usd IS NULL THEN 1 ELSE 0 END) AS unpriced "
        "FROM tool_executions WHERE tenant_id=? GROUP BY tool_name ORDER BY amount DESC",
        (auth["tenant"],),
    ).fetchall()
    return [
        {
            "tool": str(row["tool_name"]),
            "calls": int(row["calls"] or 0),
            "amount_usd": float(row["amount"] or 0),
            "unpriced_calls": int(row["unpriced"] or 0),
        }
        for row in rows
    ]


@router.post("/api/costs/tools/{execution_id}", response_model=ToolCostRecorded, response_model_exclude_unset=True)
def record_tool_cost(
    execution_id: str,
    body: dict,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """为一次工具调用登记外部成本（管理员）；金额单位 USD。"""
    require_admin(db, auth)
    try:
        amount = float(body.get("amount_usd"))
    except (TypeError, ValueError):
        raise HTTPException(422, "amount_usd must be a number")
    if amount < 0:
        raise HTTPException(422, "amount_usd must be >= 0")
    updated = db.execute(
        "UPDATE tool_executions SET cost_usd=? WHERE id=? AND tenant_id=?",
        (amount, execution_id, auth["tenant"]),
    ).rowcount
    if not updated:
        raise HTTPException(404, "Tool execution not found")
    audit(db, auth, "tool.cost.recorded", "tool_execution", execution_id, {"amount_usd": amount})
    db.commit()
    return {"execution_id": execution_id, "amount_usd": amount}

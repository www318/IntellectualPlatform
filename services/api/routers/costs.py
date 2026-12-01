"""Model price catalog, budgets and cost ledger queries.

Pricing is versioned and immutable-in-effect: history pins the ``price_id`` it
used. Budgets are tenant or project scoped. The cost endpoints read the ledger
written by :mod:`services.api.cost_ledger`; nothing here fabricates usage.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api.database import get_db, is_integrity_error
from services.api.routers.common import audit, require_admin
from services.api.routers.models import BudgetRequest, BudgetUpdateRequest, ModelPriceRequest
from services.api.security import current_user

router = APIRouter()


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
        "created_at": _iso(row["created_at"]),
        "updated_at": _iso(row["updated_at"]),
    }


@router.get("/api/model-prices")
def list_model_prices(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT * FROM model_prices WHERE tenant_id=? ORDER BY provider, model, price_version DESC",
        (auth["tenant"],),
    ).fetchall()
    return [_price(row) for row in rows]


@router.post("/api/model-prices", status_code=201)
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


@router.get("/api/budgets")
def list_budgets(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT * FROM budgets WHERE tenant_id=? ORDER BY created_at DESC", (auth["tenant"],)
    ).fetchall()
    return [_budget(row) for row in rows]


@router.post("/api/budgets", status_code=201)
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
        "(id,tenant_id,project_id,budget_type,limit_amount,currency,period,warning_threshold,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (
            budget_id, auth["tenant"], body.project_id, body.budget_type,
            body.limit_amount, body.currency.upper(), body.period, body.warning_threshold, auth["sub"],
        ),
    )
    audit(db, auth, "budget.create", "budget", budget_id, {"project_id": body.project_id})
    db.commit()
    row = db.execute("SELECT * FROM budgets WHERE id=? AND tenant_id=?", (budget_id, auth["tenant"])).fetchone()
    return _budget(row)


@router.patch("/api/budgets/{budget_id}")
def update_budget(budget_id: str, body: BudgetUpdateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    row = db.execute(
        "SELECT id FROM budgets WHERE id=? AND tenant_id=?", (budget_id, auth["tenant"])
    ).fetchone()
    if not row:
        raise HTTPException(404, "Budget not found")
    provided = body.model_dump(exclude_unset=True)
    assignments, values = [], []
    for field in ("limit_amount", "warning_threshold", "period", "status"):
        if field in provided and provided[field] is not None:
            assignments.append(f"{field}=?")
            values.append(provided[field])
    if not assignments:
        return _budget(row)
    values.extend([budget_id, auth["tenant"]])
    db.execute(
        "UPDATE budgets SET " + ", ".join(assignments) + ", updated_at=now() WHERE id=? AND tenant_id=?",
        tuple(values),
    )
    audit(db, auth, "budget.update", "budget", budget_id, {"fields": sorted(provided)})
    db.commit()
    row = db.execute("SELECT * FROM budgets WHERE id=? AND tenant_id=?", (budget_id, auth["tenant"])).fetchone()
    return _budget(row)


@router.get("/api/costs")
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


@router.get("/api/costs/summary")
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
            "SELECT c.execution_id AS key, SUM(c.amount) AS amount, COUNT(c.id) AS entries "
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

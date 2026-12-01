"""Cost Ledger: turn model usage facts into cost entries.

``model_usage`` records the fact of consumption; this module prices it. Pricing
is versioned: a cost entry pins the price it used, so historic bills never get
recomputed at today's price. Missing pricing never blocks execution — usage
stays recorded, cost simply remains unpriced.
"""
from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any

logger = logging.getLogger("ipx.cost_ledger")

MILLION = Decimal("1000000")


def resolve_price(db, tenant_id: str, provider: str, model: str) -> dict[str, Any] | None:
    """Return the currently-effective price for ``provider``/``model``, or None."""
    row = db.execute(
        "SELECT id, provider, model, price_version, currency, "
        "input_price_per_million, output_price_per_million, "
        "cached_input_price_per_million, cache_write_price_per_million "
        "FROM model_prices "
        "WHERE tenant_id=? AND provider=? AND model=? "
        # clock_timestamp(), not now(): now() is the transaction start, so a
        # request whose transaction began before a price was added would keep
        # pricing the call as unpriced even though the price already exists.
        "AND effective_from <= clock_timestamp() "
        "AND (effective_to IS NULL OR effective_to > clock_timestamp()) "
        "ORDER BY price_version DESC LIMIT 1",
        (tenant_id, provider or "", model or ""),
    ).fetchone()
    return dict(row) if row else None


def _per_token(per_million: Any) -> Decimal:
    try:
        value = Decimal(str(per_million or 0))
    except Exception:
        return Decimal("0")
    return value / MILLION


def price_usage(
    prompt_tokens: int,
    completion_tokens: int,
    cached_input_tokens: int = 0,
    cache_write_tokens: int = 0,
    price: dict[str, Any] | None = None,
) -> list[tuple[str, int, Decimal]]:
    """Return ``(cost_type, quantity, amount)`` tuples for one usage record.

    Cached input is a subset of prompt, priced at the (lower) cached rate; the
    remainder is billed as ordinary input. Reasoning tokens are observed on
    ``model_usage`` but stay inside completion for pricing (OpenAI semantics).
    """
    if not price:
        return []
    entries: list[tuple[str, int, Decimal]] = []
    prompt = max(0, int(prompt_tokens or 0))
    completion = max(0, int(completion_tokens or 0))
    cached = min(max(0, int(cached_input_tokens or 0)), prompt)
    cache_write = max(0, int(cache_write_tokens or 0))

    uncached = prompt - cached
    if uncached > 0:
        unit = _per_token(price.get("input_price_per_million"))
        if unit > 0:
            entries.append(("input_tokens", uncached, unit * uncached))
    if cached > 0:
        unit = _per_token(price.get("cached_input_price_per_million"))
        if unit > 0:
            entries.append(("cached_input_tokens", cached, unit * cached))
    if completion > 0:
        unit = _per_token(price.get("output_price_per_million"))
        if unit > 0:
            entries.append(("output_tokens", completion, unit * completion))
    if cache_write > 0:
        unit = _per_token(price.get("cache_write_price_per_million"))
        if unit > 0:
            entries.append(("cache_write_tokens", cache_write, unit * cache_write))
    return entries


def ensure_cost_entry(
    db,
    tenant_id: str,
    *,
    usage_record_id: str,
    execution_id: str | None,
    agent_run_id: str | None,
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_input_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> Decimal:
    """Price one usage record and write cost_entries; returns total amount.

    Each cost entry pins the price version it used. The usage row is backfilled
    with ``price_version_id`` and ``cost_usd`` so the usage report shows cost.
    Callers keep this best-effort: a failure must never break the request.
    """
    price = resolve_price(db, tenant_id, provider, model)
    if not price:
        # No catalog entry: the usage fact stays, its cost is unknown. Marking it
        # here is what lets /api/costs/integrity name the gap instead of the
        # ledger quietly looking complete.
        db.execute(
            "UPDATE model_usage SET cost_status='unpriced' WHERE id=? AND tenant_id=?",
            (usage_record_id, tenant_id),
        )
        return Decimal("0")
    total = Decimal("0")
    for cost_type, quantity, amount in price_usage(
        prompt_tokens, completion_tokens, cached_input_tokens, cache_write_tokens, price
    ):
        if amount <= 0:
            continue
        db.execute(
            "INSERT INTO cost_entries(id,tenant_id,execution_id,agent_run_id,usage_record_id,price_id,"
            "cost_type,quantity,unit_price,amount,currency,calculation_status) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()), tenant_id, execution_id, agent_run_id, usage_record_id,
                price["id"], cost_type, quantity,
                float(amount / quantity) if quantity else 0.0,
                float(amount), str(price.get("currency") or "USD"), "estimated",
            ),
        )
        total += amount
    db.execute(
        "UPDATE model_usage SET price_version_id=?, provider=?, cost_usd=?, cost_status='priced' "
        "WHERE id=? AND tenant_id=?",
        (price["id"], provider or "", float(total), usage_record_id, tenant_id),
    )
    return total

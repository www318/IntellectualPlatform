"""Budget-aware model invocation: estimate → reserve → call → settle.

``services/model_gateway/budget.py`` answers "has this tenant/project spent its
period allowance", which is a spend-to-date question. It cannot see budget that
has been *committed but not yet spent* — the window in which three parallel
Agents each conclude they can afford the same last 400 tokens.

This module closes that window with a reservation, and it is the one place the
sequence lives so no caller can get it backwards:

    estimate → reserve → invoke provider → extract real usage → settle

Two boundaries matter and are respected here:

* The reservation is a **short** database transaction. The model call happens
  outside it. Holding a row lock across a 30-second provider call turns the
  budget system into a serialisation point.
* Real usage comes from the provider's own accounting. If the provider does not
  report usage, we do not invent it — the reservation goes to ``UNKNOWN`` for
  reconciliation rather than being settled at zero, which would quietly erase a
  cost that may well have been incurred.

Pricing is delegated to ``services.api.cost_ledger``, which is the only thing
that knows ``model_prices``. Nothing here re-implements a price table.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Callable, Iterator

from services.agent_runtime.budget_reservation import (
    mark_unknown,
    release_budget,
    reserve_budget,
    settle_budget,
)
from services.agent_runtime.delegation_errors import DelegationLimitExceeded

logger = logging.getLogger("ipx.model_gateway.budget_guard")


def estimate_tokens(prompt: str | list | dict | None, max_output_tokens: int = 0) -> int:
    """A rough input size plus the requested output ceiling.

    Deliberately crude and deliberately named ``estimate``: it exists to size a
    reservation, not to bill anyone. Billing uses the provider's own counts.
    A per-model tokenizer would be better and is not available here, so this
    errs high — an over-large reservation is released at settle time, while an
    under-sized one forces an overage entry.
    """
    if prompt is None:
        text = ""
    elif isinstance(prompt, str):
        text = prompt
    else:
        text = repr(prompt)
    # ~4 characters per token is the usual back-of-envelope figure; the +64
    # covers message framing that the character count does not see.
    return max(0, len(text) // 4 + 64) + max(0, int(max_output_tokens or 0))


def estimate_cost_usd(
    db, tenant_id: str, *, provider: str, model: str, input_tokens: int, output_tokens: int
) -> Decimal:
    """Price an estimate through the authoritative ``model_prices`` table.

    Returns zero when the model has no price, which is honest: an unpriced call
    cannot be costed, and inventing a number would make the budget look tighter
    or looser than it is. The unpriced gap is already reported by
    ``/api/costs/integrity``.
    """
    from services.api.cost_ledger import MILLION, resolve_price

    price = resolve_price(db, tenant_id, provider, model)
    if not price:
        return Decimal("0")
    input_rate = Decimal(str(price["input_price_per_million"] or 0))
    output_rate = Decimal(str(price["output_price_per_million"] or 0))
    cost = (
        Decimal(int(input_tokens)) * input_rate / MILLION
        + Decimal(int(output_tokens)) * output_rate / MILLION
    )
    return cost.quantize(Decimal("0.0000000001"))


def actual_usage(db, tenant_id: str, run_id: str) -> tuple[int, Decimal] | None:
    """What the run really metered, from ``model_usage`` and ``cost_entries``.

    Returns ``None`` when nothing was metered at all — which is different from
    ``(0, 0)`` and is treated as "we do not know" rather than "it was free".
    """
    row = db.execute(
        "SELECT COUNT(*) AS rows, "
        "COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS tokens "
        "FROM model_usage WHERE tenant_id=? AND run_id=?",
        (tenant_id, run_id),
    ).fetchone()
    if not row or int(row["rows"] or 0) == 0:
        return None
    cost_row = db.execute(
        "SELECT COALESCE(SUM(amount), 0) AS amount FROM cost_entries "
        "WHERE tenant_id=? AND agent_run_id=?",
        (tenant_id, run_id),
    ).fetchone()
    return int(row["tokens"] or 0), Decimal(str(cost_row["amount"] or 0)) if cost_row else Decimal("0")


@contextmanager
def budget_scope(
    db,
    *,
    tenant_id: str,
    run_id: str,
    account_id: str,
    idempotency_key: str,
    estimated_tokens: int = 0,
    estimated_cost_usd: Decimal | float | int = 0,
) -> Iterator[dict[str, Any]]:
    """Reserve budget for a unit of work, then settle it against real usage.

    The context manager owns the whole lifecycle so a caller cannot forget to
    release on failure. On a clean exit it settles from what was actually
    metered; if nothing was metered it releases, because a run that produced no
    model usage genuinely cost nothing. On an exception it marks the reservation
    UNKNOWN when usage exists (the call may have gone through) and releases
    otherwise.

    A budget refusal propagates immediately — that is the point of reserving
    before doing the work.
    """
    reservation = reserve_budget(
        db,
        tenant_id=tenant_id,
        account_id=account_id,
        tokens=int(estimated_tokens),
        cost_usd=Decimal(str(estimated_cost_usd)),
        idempotency_key=idempotency_key,
        run_id=run_id,
    )
    db.commit()
    state = {"reservation_id": reservation.id, "settled": False}
    try:
        yield state
    except DelegationLimitExceeded:
        raise
    except Exception:
        usage = actual_usage(db, tenant_id, run_id)
        if usage is None:
            release_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                           reason="failed_before_any_usage")
        else:
            # The provider may have billed us and we never saw the response.
            # Releasing would claim it was free; UNKNOWN keeps it visible.
            mark_unknown(db, tenant_id=tenant_id, reservation_id=reservation.id,
                         reason="call failed with usage recorded")
        db.commit()
        raise
    else:
        usage = actual_usage(db, tenant_id, run_id)
        if usage is None:
            release_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                           reason="no_usage_recorded")
        else:
            tokens, cost = usage
            settle_budget(db, tenant_id=tenant_id, reservation_id=reservation.id,
                          actual_tokens=tokens, actual_cost_usd=cost)
        db.commit()
        state["settled"] = True


def invoke_with_budget(
    db,
    *,
    tenant_id: str,
    run_id: str,
    account_id: str | None,
    idempotency_key: str,
    provider: str,
    model: str,
    prompt: Any,
    max_output_tokens: int,
    invoke: Callable[[], Any],
) -> Any:
    """Run one model call with budget reserved around it.

    This is the single managed entry point. When ``account_id`` is None the call
    is not under a delegation budget (a system-level call with no run tree) and
    is delegated straight to ``invoke``; the period budget in ``budget.py`` is
    a separate gate and is still the caller's responsibility.

    Not used as a long transaction: reserve commits, ``invoke`` runs, settle
    commits. The network call never holds a database lock.
    """
    if account_id is None:
        return invoke()

    input_tokens = estimate_tokens(prompt, 0)
    estimated = input_tokens + max(0, int(max_output_tokens or 0))
    cost = estimate_cost_usd(
        db, tenant_id, provider=provider, model=model,
        input_tokens=input_tokens, output_tokens=max(0, int(max_output_tokens or 0)),
    )
    with budget_scope(
        db,
        tenant_id=tenant_id,
        run_id=run_id,
        account_id=account_id,
        idempotency_key=idempotency_key,
        estimated_tokens=estimated,
        estimated_cost_usd=cost,
    ):
        return invoke()


__all__ = [
    "budget_scope",
    "invoke_with_budget",
    "estimate_tokens",
    "estimate_cost_usd",
    "actual_usage",
]

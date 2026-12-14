"""Model usage accounting.

Every call that leaves the platform to an LLM goes through here, so the
``model_usage`` table is a complete record of what was spent and for what
purpose (``answer``, ``planner``, ``rerank``, ...). The table is tenant scoped
and read back by ``GET /api/model-usage``.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

logger = logging.getLogger("ipx.model_gateway.usage")

#: Purposes the platform currently bills for. Kept explicit so a typo cannot
#: silently create a new, invisible category in reports.
PURPOSES = (
    "answer",
    "planner",
    "rerank",
    "embedding",
    "tool",
    "memory",
    "code_review",
    "change_digest",
    "change_review",
    "reviewer",
)


def record_usage(
    db,
    tenant_id: str,
    purpose: str,
    *,
    model: str = "",
    provider: str = "",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cached_input_tokens: int = 0,
    reasoning_tokens: int = 0,
    cache_write_tokens: int = 0,
    latency_ms: int = 0,
    status: str = "ok",
    run_id: str | None = None,
    agent_execution_id: str | None = None,
    step_id: str | None = None,
    details: dict[str, Any] | None = None,
    price: bool = True,
) -> str | None:
    """Best-effort usage write; a failure must never fail the request.

    ``price=False`` 跳过计价：调用未返回真实 Usage（超时/失败）时保留
    ``cost_status='unknown'``（未知用量/未确认成本），不虚构 Token、
    不把未知成本记成 0。返回 usage_record_id（写入失败返回 None）。
    """
    if not tenant_id:
        return None
    try:
        import services.metrics as metrics

        metrics.inc("ipx_llm_calls_total", {"purpose": purpose, "status": status})
        metrics.inc("ipx_llm_tokens_total", {"purpose": purpose, "model": model or "unknown", "kind": "prompt"},
                    float(prompt_tokens or 0))
        metrics.inc("ipx_llm_tokens_total", {"purpose": purpose, "model": model or "unknown", "kind": "completion"},
                    float(completion_tokens or 0))
    except Exception:  # metrics are best effort
        pass
    usage_id = str(uuid.uuid4())
    try:
        from services.model_gateway.call_control import current_call_context

        call_context = current_call_context()
        authorization_id = call_context.authorization_id if call_context is not None else None
    except Exception:
        authorization_id = None
    try:
        # Accounting runs inside savepoints so a pricing or insert failure is
        # contained: the caller's transaction survives, the usage row keeps its
        # fact, and the gap is queryable through ``cost_status`` instead of
        # living only in a log line.
        db.execute("SAVEPOINT model_usage_write")
        db.execute(
            "INSERT INTO model_usage"
            "(id,tenant_id,purpose,model,provider,prompt_tokens,completion_tokens,"
            "cached_input_tokens,reasoning_tokens,cache_write_tokens,latency_ms,status,"
            "run_id,agent_execution_id,step_id,authorization_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                usage_id, tenant_id, purpose[:40], model[:160], provider[:80],
                int(prompt_tokens or 0), int(completion_tokens or 0),
                int(cached_input_tokens or 0), int(reasoning_tokens or 0), int(cache_write_tokens or 0),
                int(latency_ms or 0), status[:24],
                run_id, agent_execution_id, (step_id or "")[:64] or None, authorization_id,
            ),
        )
        if price:
            try:
                from services.api.cost_ledger import ensure_cost_entry

                db.execute("SAVEPOINT model_usage_price")
                ensure_cost_entry(
                    db, tenant_id,
                    usage_record_id=usage_id, execution_id=run_id, agent_run_id=agent_execution_id,
                    provider=provider, model=model,
                    prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                    cached_input_tokens=cached_input_tokens, cache_write_tokens=cache_write_tokens,
                )
                db.execute("RELEASE SAVEPOINT model_usage_price")
            except Exception as cost_error:  # pricing is best effort, but visible
                db.execute("ROLLBACK TO SAVEPOINT model_usage_price")
                db.execute(
                    "UPDATE model_usage SET cost_status='error' WHERE id=? AND tenant_id=?",
                    (usage_id, tenant_id),
                )
                logger.warning("could not price model usage purpose=%s: %s", purpose, cost_error)
        db.execute("RELEASE SAVEPOINT model_usage_write")
        db.commit()
        return usage_id
    except Exception as error:  # never let accounting break the request
        try:
            db.execute("ROLLBACK TO SAVEPOINT model_usage_write")
        except Exception:
            pass
        try:
            metrics.inc("ipx_model_usage_write_failed_total", {"purpose": purpose})
        except Exception:
            pass
        logger.warning("could not record model usage purpose=%s: %s", purpose, error)
        if details:
            logger.debug("model usage details: %s", details)
        return None

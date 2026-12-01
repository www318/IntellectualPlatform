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
PURPOSES = ("answer", "planner", "rerank", "embedding", "tool", "memory", "code_review")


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
) -> None:
    """Best-effort usage write; a failure must never fail the request."""
    if not tenant_id:
        return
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
        db.execute(
            "INSERT INTO model_usage"
            "(id,tenant_id,purpose,model,provider,prompt_tokens,completion_tokens,"
            "cached_input_tokens,reasoning_tokens,cache_write_tokens,latency_ms,status,"
            "run_id,agent_execution_id,step_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                usage_id, tenant_id, purpose[:40], model[:160], provider[:80],
                int(prompt_tokens or 0), int(completion_tokens or 0),
                int(cached_input_tokens or 0), int(reasoning_tokens or 0), int(cache_write_tokens or 0),
                int(latency_ms or 0), status[:24],
                run_id, agent_execution_id, (step_id or "")[:64] or None,
            ),
        )
        # Price the usage into cost_entries when a price exists. Kept best-effort:
        # an unpriced call is a report gap, never a request failure.
        try:
            from services.api.cost_ledger import ensure_cost_entry

            ensure_cost_entry(
                db, tenant_id,
                usage_record_id=usage_id, execution_id=run_id, agent_run_id=agent_execution_id,
                provider=provider, model=model,
                prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                cached_input_tokens=cached_input_tokens, cache_write_tokens=cache_write_tokens,
            )
        except Exception as cost_error:  # pricing is best effort
            logger.warning("could not price model usage purpose=%s: %s", purpose, cost_error)
        db.commit()
    except Exception as error:  # never let accounting break the request
        logger.warning("could not record model usage purpose=%s: %s", purpose, error)
        if details:
            logger.debug("model usage details: %s", details)

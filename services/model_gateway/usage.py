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
PURPOSES = ("answer", "planner", "rerank", "embedding", "tool")


def record_usage(
    db,
    tenant_id: str,
    purpose: str,
    *,
    model: str = "",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    latency_ms: int = 0,
    status: str = "ok",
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
    try:
        db.execute(
            "INSERT INTO model_usage(id,tenant_id,purpose,model,prompt_tokens,completion_tokens,latency_ms,status) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()), tenant_id, purpose[:40], model[:160],
                int(prompt_tokens or 0), int(completion_tokens or 0), int(latency_ms or 0), status[:24],
            ),
        )
        db.commit()
    except Exception as error:  # never let accounting break the request
        logger.warning("could not record model usage purpose=%s: %s", purpose, error)
        if details:
            logger.debug("model usage details: %s", details)

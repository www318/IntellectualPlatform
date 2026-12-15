"""Per-run authorization for outbound model calls.

The quota is deliberately enforced at the model transport boundary, not at
individual use cases: planner calls, retries, fallbacks and background memory
extraction all pass through an ``OpenAIChatClient``/``FallbackChatClient``.
Each outbound attempt claims one request against the run's authorization in a
short independent transaction (``SELECT ... FOR UPDATE``), so concurrent tasks
cannot overspend the last slot. A claim survives timeouts as ``unknown`` —
the provider may have received the request even though no answer arrived.

When no call context is installed (unit tests of the bare client, tools that
run outside a credited run, legacy paths) the helpers are no-ops.
"""
from __future__ import annotations

import contextvars
import logging
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Iterator

logger = logging.getLogger("ipx.model_gateway.call_control")

#: Purposes that consume paid model requests. Kept aligned with
#: ``services.model_gateway.usage.PURPOSES``.
KNOWN_PURPOSES = ("answer", "planner", "memory", "tool", "rerank")
DEFAULT_ALLOWED_PURPOSES = ("answer", "planner", "memory", "tool")
DEFAULT_MAX_REQUESTS = 16
DEFAULT_TTL_SECONDS = 3600


class ModelCallDenied(RuntimeError):
    """The run has no usable authorization for this outbound model request."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ModelCallContext:
    authorization_id: str
    tenant_id: str
    run_id: str
    purpose: str
    allowed_purposes: tuple[str, ...]
    max_requests: int
    allow_fallback: bool


_CURRENT: contextvars.ContextVar[ModelCallContext | None] = contextvars.ContextVar(
    "ipx_model_call_context", default=None,
)


@dataclass(frozen=True)
class ClaimedModelRequest:
    """One successfully claimed outbound attempt. Call ``finish`` when done."""

    request_id: str
    tenant_id: str
    authorization_id: str
    attempt_key: str

    def finish(self, status: str = "completed", reason: str = "") -> None:
        finish_model_request(self.request_id, status, reason=reason, tenant_id=self.tenant_id)


def current_call_context() -> ModelCallContext | None:
    return _CURRENT.get()


def _context_from_row(row: Any, purpose: str = "answer") -> ModelCallContext:
    raw = row["allowed_purposes"]
    if isinstance(raw, (list, tuple)):
        allowed = tuple(str(item).strip().lower() for item in raw if str(item).strip())
    else:
        allowed = tuple(item.strip().lower() for item in str(raw or "").split(",") if item.strip())
    return ModelCallContext(
        authorization_id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        run_id=str(row["run_id"]),
        purpose=purpose,
        allowed_purposes=allowed,
        max_requests=int(row["max_requests"] or 0),
        allow_fallback=bool(row["allow_fallback"]),
    )


def install_call_context(row: Any, *, purpose: str = "answer") -> ModelCallContext:
    """Activate an authorization row for the current async context."""
    context = _context_from_row(row, purpose=purpose)
    _CURRENT.set(context)
    return context


def clear_call_context() -> None:
    _CURRENT.set(None)


@contextmanager
def call_purpose(purpose: str) -> Iterator[ModelCallContext | None]:
    """Label model calls made inside this block with one purpose."""
    context = _CURRENT.get()
    if context is None:
        yield None
        return
    token = _CURRENT.set(replace(context, purpose=purpose))
    try:
        yield _CURRENT.get()
    finally:
        _CURRENT.reset(token)


@contextmanager
def authorization_scope_for_run(
    db, tenant_id: str, run_id: str, *, purpose: str,
) -> Iterator[ModelCallContext | None]:
    """Re-attach the run's latest authorization in a worker thread.

    Threads do not inherit context variables from the request that scheduled
    them, so background memory extraction reads the authorization back from
    the database. If none exists (older runs, direct unit-level calls), this
    is a no-op and the legacy behaviour is preserved.
    """
    context = _CURRENT.get()
    if context is not None and context.run_id == str(run_id) and context.tenant_id == str(tenant_id):
        token = _CURRENT.set(replace(context, purpose=purpose))
        try:
            yield _CURRENT.get()
        finally:
            _CURRENT.reset(token)
        return
    row = db.execute(
        "SELECT * FROM model_call_authorizations WHERE tenant_id=? AND run_id=? "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, str(run_id)),
    ).fetchone()
    if row is None:
        yield None
        return
    token = _CURRENT.set(_context_from_row(row, purpose=purpose))
    try:
        yield _CURRENT.get()
    finally:
        _CURRENT.reset(token)


def fallback_allowed() -> bool:
    """Whether the current authorization permits provider fallback."""
    context = _CURRENT.get()
    if context is None:
        return True  # legacy / unit-level calls: unchanged behaviour
    return context.allow_fallback


def _limit_value(limits: Any, name: str, default: Any) -> Any:
    if limits is None:
        return default
    if isinstance(limits, dict):
        value = limits.get(name, default)
    else:
        value = getattr(limits, name, default)
    return default if value is None else value


def _normalize_purposes(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        raw = value.split(",")
    else:
        raw = list(value or ())
    purposes: list[str] = []
    for item in raw:
        purpose = str(item).strip().lower()
        if purpose and purpose not in purposes:
            purposes.append(purpose)
    if not purposes:
        purposes = list(DEFAULT_ALLOWED_PURPOSES)
    return tuple(purposes)


def ensure_run_authorization(
    db,
    *,
    tenant_id: str,
    user_id: str | None,
    run_id: str,
    conversation_id: str | None,
    explicit_model: bool = False,
    limits: Any = None,
) -> dict[str, Any]:
    """Create (or reuse) the authorization that governs one run's model calls.

    Creation happens on the caller's ``db`` connection and is committed
    immediately because concurrent claim transactions use their own
    connections. Calling it twice for the same run (resume) returns the latest
    authorization so remaining quota is carried forward instead of refilled.
    """
    existing = db.execute(
        "SELECT * FROM model_call_authorizations WHERE tenant_id=? AND run_id=? "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, str(run_id)),
    ).fetchone()
    if existing is not None:
        return dict(existing)

    max_requests = int(_limit_value(limits, "max_requests", DEFAULT_MAX_REQUESTS))
    if max_requests < 1 or max_requests > 100:
        max_requests = DEFAULT_MAX_REQUESTS
    ttl_seconds = int(_limit_value(limits, "ttl_seconds", DEFAULT_TTL_SECONDS))
    ttl_seconds = max(60, min(ttl_seconds, 86400))
    allowed = _normalize_purposes(_limit_value(limits, "allowed_purposes", DEFAULT_ALLOWED_PURPOSES))
    requested_fallback = _limit_value(limits, "allow_fallback", None)
    allow_fallback = (not explicit_model) if requested_fallback is None else bool(requested_fallback)
    authorization_id = str(uuid.uuid4())
    expires_at = datetime.now(UTC) + timedelta(seconds=ttl_seconds)
    db.execute(
        "INSERT INTO model_call_authorizations"
        "(id, tenant_id, user_id, run_id, conversation_id, allowed_purposes, "
        " max_requests, used_requests, allow_fallback, expires_at, status) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            authorization_id, tenant_id, user_id, str(run_id),
            str(conversation_id) if conversation_id else None,
            ",".join(allowed), max_requests, 0, allow_fallback, expires_at, "active",
        ),
    )
    db.commit()
    row = db.execute(
        "SELECT * FROM model_call_authorizations WHERE id=? AND tenant_id=?",
        (authorization_id, tenant_id),
    ).fetchone()
    return dict(row) if row is not None else {
        "id": authorization_id, "tenant_id": tenant_id, "user_id": user_id,
        "run_id": str(run_id), "conversation_id": str(conversation_id) if conversation_id else None,
        "allowed_purposes": ",".join(allowed), "max_requests": max_requests,
        "used_requests": 0, "allow_fallback": allow_fallback, "expires_at": expires_at,
        "status": "active", "created_at": datetime.now(UTC), "updated_at": datetime.now(UTC),
    }


def _claim_denied(conn, context: ModelCallContext, *, reason: str, message: str, model: str, key: str) -> ModelCallDenied:
    """Write a visible rejection record and return the exception to raise later."""
    conn.execute(
        "INSERT INTO model_call_requests"
        "(id, tenant_id, authorization_id, request_key, purpose, model, status, reason) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (str(uuid.uuid4()), context.tenant_id, context.authorization_id, key,
         context.purpose, model[:160], "denied", reason),
    )
    return ModelCallDenied(reason, message)


def claim_model_request(request_key: str, *, model: str = "") -> ClaimedModelRequest | None:
    """Atomically reserve one outbound request against the current authorization.

    Returns ``None`` outside an authorization (legacy behaviour). Raises
    ``ModelCallDenied`` when the authorization is missing/expired/exhausted,
    the purpose is not allowed, or the same request key was already claimed.
    """
    context = _CURRENT.get()
    if context is None:
        return None
    key = (str(request_key or "").strip() or uuid.uuid4().hex)[:200]
    try:
        from services.api.database import connect
    except Exception as error:  # pragma: no cover - import failure is fatal anyway
        raise ModelCallDenied("authorization_unavailable", "模型调用授权服务暂不可用，已取消外发。") from error

    denial: ModelCallDenied | None = None
    claimed_id: str | None = None
    try:
        with connect(context.tenant_id) as conn:
            row = conn.execute(
                "SELECT * FROM model_call_authorizations WHERE id=? AND tenant_id=? FOR UPDATE",
                (context.authorization_id, context.tenant_id),
            ).fetchone()
            if row is None:
                raise ModelCallDenied("authorization_missing", "模型调用授权不存在或已失效，已取消外发。")
            allowed = _normalize_purposes(row["allowed_purposes"])
            max_requests = int(row["max_requests"] or 0)
            used = int(row["used_requests"] or 0)
            purpose = str(context.purpose or "").strip().lower() or "answer"
            existing = conn.execute(
                "SELECT status FROM model_call_requests WHERE authorization_id=? AND request_key=?",
                (context.authorization_id, key),
            ).fetchone()
            if existing is not None:
                raise ModelCallDenied("duplicate_request", "该模型请求已经提交过，未重复发送。")
            unresolved = conn.execute(
                "SELECT id FROM model_call_requests "
                "WHERE authorization_id=? AND status='unknown' LIMIT 1",
                (context.authorization_id,),
            ).fetchone()
            expires_at = row["expires_at"]
            if expires_at is not None and getattr(expires_at, "tzinfo", None) is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if unresolved is not None:
                denial = _claim_denied(
                    conn, context, reason="unknown_outcome", model=model, key=key,
                    message=(
                        "上一次模型请求的结果未知，可能已经送达。为避免重复外发，"
                        "本次不重试，也不会切换备用模型；请先核对服务端结果。"
                    ),
                )
            elif row["status"] == "active" and expires_at is not None and expires_at <= datetime.now(UTC):
                conn.execute(
                    "UPDATE model_call_authorizations SET status='expired', updated_at=now() WHERE id=?",
                    (context.authorization_id,),
                )
                denial = _claim_denied(
                    conn, context, reason="expired", model=model, key=key,
                    message=f"本次模型调用授权已于 {expires_at.isoformat()} 过期，请重新发起。",
                )
            elif row["status"] in {"revoked", "expired"}:
                denial = _claim_denied(
                    conn, context, reason=str(row["status"]), model=model, key=key,
                    message="本次模型调用授权已失效，请重新发起。",
                )
            elif used >= max_requests or row["status"] == "exhausted":
                if row["status"] == "active":
                    conn.execute(
                        "UPDATE model_call_authorizations SET status='exhausted', updated_at=now() WHERE id=?",
                        (context.authorization_id,),
                    )
                denial = _claim_denied(
                    conn, context, reason="quota_exhausted", model=model, key=key,
                    message=f"本次模型调用授权已用完（最多 {max_requests} 次，已用 {used} 次），请重新授权后再试。",
                )
            elif purpose not in allowed:
                denial = _claim_denied(
                    conn, context, reason="purpose_not_allowed", model=model, key=key,
                    message=f"本次授权不允许 “{purpose}” 用途的外部模型调用。",
                )
            else:
                claimed_id = str(uuid.uuid4())
                conn.execute(
                    "INSERT INTO model_call_requests"
                    "(id, tenant_id, authorization_id, request_key, purpose, model, status) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (claimed_id, context.tenant_id, context.authorization_id, key,
                     purpose, model[:160], "authorized"),
                )
                new_used = used + 1
                conn.execute(
                    "UPDATE model_call_authorizations SET used_requests=?, "
                    "status=CASE WHEN ? >= max_requests THEN 'exhausted' ELSE 'active' END, "
                    "updated_at=now() WHERE id=?",
                    (new_used, new_used, context.authorization_id),
                )
        # Leaving the with block commits either the claim or the denial record.
    except ModelCallDenied:
        raise
    except Exception as error:
        logger.warning("model call authorization unavailable for run %s: %s", context.run_id, error)
        raise ModelCallDenied("authorization_unavailable", "模型调用授权服务暂不可用，已取消外发。") from error
    if denial is not None:
        raise denial
    if claimed_id is None:  # defensive; a committed claim must exist here
        raise ModelCallDenied("authorization_unavailable", "模型调用授权校验失败，已取消外发。")
    return ClaimedModelRequest(
        request_id=claimed_id, tenant_id=context.tenant_id,
        authorization_id=context.authorization_id, attempt_key=key,
    )


def finish_model_request(request_id: str, status: str, *, reason: str = "", tenant_id: str | None = None) -> None:
    """Mark a claimed request completed/failed/unknown (best effort, never deducts)."""
    allowed_status = {"completed", "failed", "unknown"}
    if status not in allowed_status or not request_id:
        return
    tenant = tenant_id or ((_CURRENT.get().tenant_id) if _CURRENT.get() is not None else None)
    if not tenant:
        return
    try:
        from services.api.database import connect

        with connect(tenant) as conn:
            conn.execute(
                "UPDATE model_call_requests SET status=?, reason=?, finished_at=now() "
                "WHERE id=? AND tenant_id=? AND status='authorized'",
                (status, (reason or "")[:500], request_id, tenant),
            )
    except Exception as error:
        logger.warning("could not finalize model call request %s: %s", request_id, error)


def failure_status(error: BaseException) -> str:
    """Classify a transport failure conservatively.

    A timeout or a failure while reading/writing the response can happen after
    the provider received and billed the request. Those outcomes are unknown,
    not failures that the gateway may immediately retry.
    """
    if isinstance(error, (TimeoutError,)):
        return "unknown"
    try:
        import httpx

        if isinstance(error, (
            httpx.TimeoutException, httpx.ReadTimeout, httpx.WriteTimeout, httpx.ConnectTimeout,
            httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError,
        )):
            return "unknown"
    except Exception:
        pass
    name = type(error).__name__.lower()
    if "timeout" in name:
        return "unknown"
    return "failed"


def latest_authorization(db, tenant_id: str, run_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM model_call_authorizations WHERE tenant_id=? AND run_id=? "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, run_id),
    ).fetchone()
    return dict(row) if row is not None else None


def list_authorization_requests(db, tenant_id: str, authorization_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT id, authorization_id, request_key, purpose, model, status, reason, created_at, finished_at "
        "FROM model_call_requests WHERE tenant_id=? AND authorization_id=? ORDER BY created_at, id",
        (tenant_id, authorization_id),
    ).fetchall()
    return [dict(row) for row in rows]


def run_model_call_summary(db, tenant_id: str, run_id: str) -> dict[str, Any]:
    """What a run was allowed to spend and what its model calls actually did."""
    authorization = latest_authorization(db, tenant_id, run_id)
    if authorization is None:
        return {"run_id": str(run_id), "authorizations": [], "usage": []}
    requests = list_authorization_requests(db, tenant_id, str(authorization["id"]))
    allowed = [item for item in str(authorization.get("allowed_purposes") or "").split(",") if item]
    max_requests = int(authorization.get("max_requests") or 0)
    used = int(authorization.get("used_requests") or 0)
    unresolved_unknown = sum(1 for item in requests if item.get("status") == "unknown")
    auth_view = {
        "id": str(authorization["id"]),
        "run_id": str(authorization.get("run_id") or run_id),
        "conversation_id": authorization.get("conversation_id"),
        "max_requests": max_requests,
        "used_requests": used,
        "remaining_requests": max(0, max_requests - used),
        "unresolved_unknown_requests": unresolved_unknown,
        "paused_for_unknown": unresolved_unknown > 0,
        "allowed_purposes": allowed,
        "allow_fallback": bool(authorization.get("allow_fallback")),
        "status": str(authorization.get("status") or "active"),
        "expires_at": authorization.get("expires_at"),
        "created_at": authorization.get("created_at"),
        "updated_at": authorization.get("updated_at"),
        "requests": requests,
    }
    usage_rows = db.execute(
        "SELECT purpose, model, count(*) AS records, "
        "COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens, "
        "COALESCE(SUM(completion_tokens), 0) AS completion_tokens, "
        "COALESCE(SUM(cached_input_tokens), 0) AS cached_input_tokens, "
        "COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens, "
        "COALESCE(SUM(latency_ms), 0) AS latency_ms, "
        "CASE WHEN bool_or(cost_status = 'unknown') OR bool_or(status IN ('error','denied')) "
        "THEN NULL ELSE SUM(cost_usd) END AS cost_usd, "
        "bool_or(cost_status = 'unknown') OR bool_or(status IN ('error','denied')) AS unknown_cost "
        "FROM model_usage WHERE tenant_id=? AND run_id=? "
        "GROUP BY purpose, model ORDER BY purpose, model",
        (tenant_id, str(run_id)),
    ).fetchall()
    usage = []
    for row in usage_rows:
        cost = row["cost_usd"]
        usage.append({
            "purpose": str(row["purpose"] or ""),
            "model": str(row["model"] or ""),
            "records": int(row["records"] or 0),
            "prompt_tokens": int(row["prompt_tokens"] or 0),
            "completion_tokens": int(row["completion_tokens"] or 0),
            "cached_input_tokens": int(row["cached_input_tokens"] or 0),
            "reasoning_tokens": int(row["reasoning_tokens"] or 0),
            "latency_ms": int(row["latency_ms"] or 0),
            "cost_usd": None if cost is None else float(cost),
            "unknown_cost": bool(row["unknown_cost"]),
        })
    return {"run_id": str(run_id), "authorizations": [auth_view], "usage": usage}

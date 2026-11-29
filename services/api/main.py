"""IPX HTTP API entry point.

The routes themselves live in ``services/api/routers`` split by capability. This
module only builds the application, mounts the static workspace and keeps the
historical import surface (``app``, ``QueryRequest``, ``execute_agent_run``)
that other services and tests rely on.
"""
from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

import services.metrics as metrics
from services.api import ratelimit
from services.api.database import initialize
from services.api.routers import ROUTERS
from services.api.secrets import validate_startup
from services.observability import setup_tracing

# Re-exported: callers outside the API module import these names from here.
from services.api.routers.agent import execute_agent_run  # noqa: F401
from services.api.routers.common import (  # noqa: F401
    audit,
    db_datetime,
    dispatch_ingestion,
    knowledge_answer,
    owned_kb,
    require_admin,
    user_row,
)
from services.api.routers.models import QueryRequest, WorkflowDefinitionRequest  # noqa: F401


@asynccontextmanager
async def lifespan(_: FastAPI):
    validate_startup()
    initialize()
    try:
        from services.api.external_sources import ensure_all_tenants

        ensure_all_tenants()
    except Exception:  # 外部知识源不可用不应阻断 API 启动
        import logging

        logging.getLogger("ipx.api").exception("external source bootstrap failed")
    yield


app = FastAPI(title="IPX API", version="0.1.0", description="Enterprise Knowledge & Agent Platform", lifespan=lifespan)


@app.middleware("http")
async def rate_limit_and_metrics(request: Request, call_next):
    """Rate limit first, then measure. Both stay out of the business code."""
    started = time.perf_counter()
    path = request.url.path
    remaining: int | None = None

    if not ratelimit.is_exempt(path) and ratelimit.limit_per_minute() > 0:
        allowed, remaining, retry_after = ratelimit.check(_rate_scope(request))
        if not allowed:
            metrics.inc("ipx_ratelimited_total")
            response = JSONResponse(
                status_code=429,
                content={"detail": "Too many requests"},
                headers={"Retry-After": str(retry_after), "X-RateLimit-Remaining": "0"},
            )
            _record_request(request, response, started)
            return response

    response = await call_next(request)
    if remaining is not None:
        response.headers["X-RateLimit-Remaining"] = str(remaining)
    _record_request(request, response, started)
    return response


def _rate_scope(request: Request) -> str:
    """Prefer the tenant from the bearer token; fall back to the client IP."""
    tenant = ""
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        try:
            from services.api.security import decode_token

            tenant = str(decode_token(authorization[7:].strip()).get("tenant") or "")
        except Exception:
            tenant = ""
    client = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return f"{tenant or 'anon'}:{forwarded or client}"


def _record_request(request: Request, response, started: float) -> None:
    route = getattr(request.scope.get("route"), "path", None) or metrics.UNMATCHED_ROUTE
    elapsed = time.perf_counter() - started
    metrics.inc("ipx_http_requests_total", {"method": request.method, "route": route, "status": str(response.status_code)})
    metrics.observe("ipx_http_request_seconds", elapsed, {"route": route})


app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("IPX_CORS_ORIGINS", "http://localhost:8000").split(","),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "MCP-Protocol-Version", "MCP-Session-Id"],
)


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "ipx-api", "version": app.version}


for router in ROUTERS:
    app.include_router(router)

# No-op unless IPX_OTEL_ENABLED=true and the SDK is installed.
setup_tracing(app)


@app.get("/metrics")
def prometheus_metrics():
    """Prometheus scrape endpoint (text exposition, per process)."""
    lines = [metrics.render().rstrip("\n")]

    # Queue depth is state, not an event: read it at scrape time so a backlog
    # shows up even when nothing is being delivered.
    try:
        from services.api.database import connect

        with connect() as db:
            row = db.execute(
                "SELECT "
                "(SELECT COUNT(*) FROM outbox_events WHERE published_at IS NULL AND dead_lettered_at IS NULL) AS pending, "
                "(SELECT COUNT(*) FROM outbox_events WHERE dead_lettered_at IS NOT NULL) AS dead_lettered, "
                "(SELECT COUNT(*) FROM feishu_outbox_events WHERE dead_lettered_at IS NOT NULL) AS feishu_dead_lettered"
            ).fetchone()
        lines.append("# TYPE ipx_outbox_pending gauge")
        lines.append(f"ipx_outbox_pending {int(row['pending'])}")
        lines.append("# TYPE ipx_outbox_dead_lettered gauge")
        lines.append(f"ipx_outbox_dead_lettered {int(row['dead_lettered'])}")
        lines.append("# TYPE ipx_feishu_outbox_dead_lettered gauge")
        lines.append(f"ipx_feishu_outbox_dead_lettered {int(row['feishu_dead_lettered'])}")
    except Exception:  # metrics must never fail the scrape
        pass
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4; charset=utf-8")


@app.get("/api/health/ready")
def readiness():
    """Readiness probe: the API is only ready once its schema is reachable.

    Unlike ``/api/health`` this touches the database, so a load balancer can
    keep traffic away from a replica that cannot serve queries.
    """
    from services.api.database import connect

    try:
        with connect() as db:
            db.execute("SELECT 1").fetchone()
    except Exception as error:  # schema missing or database unreachable
        return JSONResponse(status_code=503, content={"status": "not-ready", "error": str(error)[:200]})
    return {"status": "ready"}


STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
PAGES_DIR = os.path.join(os.path.dirname(__file__), "pages")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/data-sources")
def data_sources_page():
    """Connector Hub 管理页；与主 SPA 分开，避免被前端构建覆盖。"""
    return FileResponse(os.path.join(PAGES_DIR, "data-sources.html"))

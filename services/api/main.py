"""IPX HTTP API entry point.

The routes themselves live in ``services/api/routers`` split by capability. This
module only builds the application, mounts the static workspace and keeps the
historical import surface (``app``, ``QueryRequest``, ``execute_agent_run``)
that other services and tests rely on.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

import services.metrics as metrics
from services.api import ratelimit
from services.api.database import initialize
from services.api.routers import ROUTERS
from services.api.secrets import strict, validate_startup
from services.observability import setup_tracing

# Re-exported: callers outside the API module import these names from here.
from services.api.routers.agent import execute_agent_run, resume_lease_watchdog  # noqa: F401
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
    # These are synchronous DB/network bootstraps; keep them off the event loop
    # so the API can answer health checks while startup work is in flight.
    await asyncio.to_thread(validate_startup)
    await asyncio.to_thread(initialize)
    try:
        from services.api.external_sources import ensure_all_tenants

        await asyncio.to_thread(ensure_all_tenants)
    except Exception:  # 外部知识源不可用不应阻断 API 启动
        import logging

        logging.getLogger("ipx.api").exception("external source bootstrap failed")
    # 审批恢复的租约看门狗：抢占成功后进程崩溃的运行由它补偿，否则审批会从
    # “等待决定”变成“已批准但卡死”。
    watchdog = asyncio.create_task(resume_lease_watchdog())
    try:
        yield
    finally:
        watchdog.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watchdog
        # A2A 协议服务端：关停时排空活跃任务，避免留下悬挂的执行协程。
        await a2a_gateway.aclose()


def _docs_urls() -> dict[str, str | None]:
    """Interactive docs and the raw schema are development affordances.

    Production serves neither. The published contract is the snapshot under
    ``contracts/openapi``, exported through ``app.openapi()`` — that keeps
    working when the URLs are disabled.
    """
    if strict():
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {"docs_url": "/docs", "redoc_url": "/redoc", "openapi_url": "/openapi.json"}


app = FastAPI(
    title="IPX API",
    version="0.1.0",
    description="Enterprise Knowledge & Agent Platform",
    lifespan=lifespan,
    **_docs_urls(),
)


class RateLimitAndMetricsMiddleware:
    """限流、计量与响应头。

    这里刻意写成纯 ASGI，而不是 `@app.middleware("http")`：后者是 Starlette 的
    BaseHTTPMiddleware，它会把下游的响应体读进内存再转发，于是 SSE 这类流式
    响应会被攒到请求结束才一次性发出——流式接口等于白做。纯 ASGI 只包住 send，
    不碰响应体。

    行为与原来的装饰器版本一致：先限流再计量，两者都不进业务代码。
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        path = scope.get("path", "")
        remaining: int | None = None

        if not ratelimit.is_exempt(path) and ratelimit.limit_per_minute() > 0:
            allowed, remaining, retry_after = await run_in_threadpool(_check_rate_limit, scope)
            if not allowed:
                metrics.inc("ipx_ratelimited_total")
                response = JSONResponse(
                    status_code=429,
                    content={"detail": "Too many requests"},
                    headers={"Retry-After": str(retry_after), "X-RateLimit-Remaining": "0"},
                )
                await response(scope, receive, send)
                _record_request(scope, 429, started)
                return

        status = 500

        async def send_wrapper(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message.get("status", 500))
                if remaining is not None:
                    headers = message.setdefault("headers", [])
                    headers.append((b"x-ratelimit-remaining", str(remaining).encode("latin-1")))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            _record_request(scope, status, started)


def _rate_scope(scope) -> str:
    """Prefer the tenant from the bearer token; fall back to the client IP."""
    headers = {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers", [])
    }
    tenant = ""
    authorization = headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        try:
            from services.api.security import decode_token

            tenant = str(decode_token(authorization[7:].strip()).get("tenant") or "")
        except Exception:
            tenant = ""
    client = scope.get("client")
    host = client[0] if client else "unknown"
    forwarded = headers.get("x-forwarded-for", "").split(",")[0].strip()
    return f"{tenant or 'anon'}:{forwarded or host}"


def _check_rate_limit(scope) -> tuple[bool, int, int]:
    """Token decode and the Redis counter run off the event loop.

    ``ratelimit.check`` keeps its fail-open policy: a Redis outage still lets
    the request through.
    """
    return ratelimit.check(_rate_scope(scope))


def _record_request(scope, status: int, started: float) -> None:
    route = getattr(scope.get("route"), "path", None) or metrics.UNMATCHED_ROUTE
    elapsed = time.perf_counter() - started
    metrics.inc("ipx_http_requests_total", {"method": scope.get("method", ""), "route": route, "status": str(status)})
    metrics.observe("ipx_http_request_seconds", elapsed, {"route": route})


app.add_middleware(RateLimitAndMetricsMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("IPX_CORS_ORIGINS", "http://localhost:8000").split(","),
    # 预览类来源（Figma Make 等）的域名会随部署变化，用正则兜住；精确来源仍走
    # IPX_CORS_ORIGINS。注意 allow_credentials=True 时白名单不能写 "*"。
    allow_origin_regex=os.getenv("IPX_CORS_ORIGIN_REGEX") or None,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    # Idempotency-Key / X-Request-Id 是人工裁决等写接口的正式请求头：漏掉它们
    # 会让浏览器预检失败，前端只能看到「无法连接服务」。
    allow_headers=[
        "Authorization",
        "Content-Type",
        "MCP-Protocol-Version",
        "MCP-Session-Id",
        "Idempotency-Key",
        "X-Request-Id",
    ],
)


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: str
    service: str
    version: str


class ReadinessResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: str
    error: str | None = None


@app.get("/api/health", response_model=HealthResponse, response_model_exclude_unset=True)
def health():
    return {"status": "ok", "service": "ipx-api", "version": app.version}


for router in ROUTERS:
    app.include_router(router)

# A2A 协议端点：外部 Agent 通过标准 A2A 协议调用 IPX 内部 Agent 的唯一入口。
# 挂在 /a2a 下，由网关按租户 slug 路由；协议对象与 JSON-RPC 分发来自官方 SDK。
from services.a2a.server.gateway import build_gateway

a2a_gateway = build_gateway()
app.mount("/a2a", a2a_gateway)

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


@app.get(
    "/api/health/ready",
    response_model=ReadinessResponse,
    response_model_exclude_unset=True,
    responses={503: {"model": ReadinessResponse}},
)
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


# 手机 H5 入口：同一个 SPA 构建，路径直达，避免 /phone 在服务端 404。
@app.get("/phone", include_in_schema=False)
@app.get("/phone/", include_in_schema=False)
def phone_console():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


# Browsers request /favicon.ico on their own even when index.html declares an
# SVG icon, so serve it here rather than letting it 404 against the SPA route.
@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    path = os.path.join(STATIC_DIR, "favicon.ico")
    if not os.path.exists(path):
        return PlainTextResponse("", status_code=204)
    return FileResponse(path, media_type="image/x-icon")


@app.get("/data-sources")
def data_sources_page():
    """Connector Hub 管理页；与主 SPA 分开，避免被前端构建覆盖。"""
    return FileResponse(os.path.join(PAGES_DIR, "data-sources.html"))

"""Browser Runtime 的内部 HTTP 服务。

仅监听容器内部网络；CDP 端口不会从 nginx 暴露。所有业务接口要求
``X-IPX-Internal-Token``（``IPX_INTERNAL_TOKEN`` 或 ``IPX_INTERNAL_TOKEN_FILE``）。
未配置令牌时一律 403：放行等于把浏览器运行时裸露给容器网络里的任何进程。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from services.browser_runtime.manager import BrowserManager
from services.browser_runtime.schemas import BrowserFetchRequest

app = FastAPI(title="IPX Browser Runtime", version="1.0")
_manager = BrowserManager()


class FetchBody(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    format: str = "markdown"
    wait: str = "done"
    tenant_id: str | None = None


class SessionBody(BaseModel):
    tenant_id: str
    profile_id: str | None = None


class ActionBody(BaseModel):
    tenant_id: str
    action: dict[str, Any]


def _authorize(token: str | None) -> None:
    expected = os.getenv("IPX_INTERNAL_TOKEN", "").strip()
    token_file = os.getenv("IPX_INTERNAL_TOKEN_FILE", "").strip()
    if token_file:
        try:
            expected = Path(token_file).read_text(encoding="utf-8").strip()
        except OSError:
            # 挂载缺失时按"未配置"拒绝，而不是让请求以 500 结束。
            expected = ""
    if not expected:
        raise HTTPException(status_code=403, detail="internal token is not configured")
    if token != expected:
        raise HTTPException(status_code=403, detail="invalid internal token")


@app.get("/health")
async def health() -> dict[str, Any]:
    return await _manager.health_check()


@app.post("/internal/browser/fetch")
async def fetch(body: FetchBody, x_ipx_internal_token: str | None = Header(default=None)) -> dict:
    _authorize(x_ipx_internal_token)
    result = await _manager.fetch(BrowserFetchRequest(
        url=body.url, format=body.format, wait=body.wait, tenant_id=body.tenant_id,
    ))
    return result.to_dict()


@app.post("/internal/browser/sessions")
async def create_session(
    body: SessionBody, x_ipx_internal_token: str | None = Header(default=None),
) -> dict:
    _authorize(x_ipx_internal_token)
    session_id = await _manager.create_session(body.model_dump())
    return {"session_id": session_id}


@app.delete("/internal/browser/sessions/{session_id}")
async def close_session(
    session_id: str, x_ipx_internal_token: str | None = Header(default=None),
) -> dict:
    _authorize(x_ipx_internal_token)
    await _manager.close_session(session_id)
    return {"status": "closed"}


@app.post("/internal/browser/sessions/{session_id}/actions")
async def execute_action(
    session_id: str, body: ActionBody, x_ipx_internal_token: str | None = Header(default=None),
) -> dict:
    _authorize(x_ipx_internal_token)
    return await _manager.execute_action(session_id, body.action, body.tenant_id)

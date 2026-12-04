"""Browser Runtime 的内部 HTTP 客户端。

配置 ``IPX_BROWSER_RUNTIME_URL`` 时，Agent Runtime / Worker 通过它访问独立的
Browser Runtime 服务；未配置时回退到进程内 ``BrowserManager``。
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from services.browser_runtime.schemas import BrowserFetchRequest, BrowserFetchResult


class RemoteBrowserManager:
    def __init__(self, base_url: str, token: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        token_file = os.getenv("IPX_INTERNAL_TOKEN_FILE", "").strip()
        if token_file:
            token = Path(token_file).read_text(encoding="utf-8").strip()
        self.token = token

    def _headers(self) -> dict[str, str]:
        return {"X-IPX-Internal-Token": self.token} if self.token else {}

    async def fetch(self, request: BrowserFetchRequest | str) -> BrowserFetchResult:
        req = BrowserFetchRequest(url=request) if isinstance(request, str) else request
        payload = {
            "url": req.url, "format": req.format, "wait": req.wait, "tenant_id": req.tenant_id,
        }
        async with httpx.AsyncClient(base_url=self.base_url, timeout=req.timeout_seconds or 60.0,
                                     trust_env=False) as client:
            response = await client.post(
                "/internal/browser/fetch", json=payload, headers=self._headers(),
            )
            response.raise_for_status()
            data = response.json()
        data["fetched_at"] = datetime.fromisoformat(data["fetched_at"])
        return BrowserFetchResult(**data)

    async def health_check(self) -> dict[str, Any]:
        async with httpx.AsyncClient(
            base_url=self.base_url, timeout=10.0, trust_env=False,
        ) as client:
            response = await client.get("/health")
            response.raise_for_status()
            return response.json()

    async def create_session(self, context: dict[str, Any]) -> str:
        async with httpx.AsyncClient(
            base_url=self.base_url, timeout=20.0, trust_env=False,
        ) as client:
            response = await client.post(
                "/internal/browser/sessions", json=context, headers=self._headers(),
            )
            response.raise_for_status()
            return str(response.json()["session_id"])

    async def close_session(self, session_id: str) -> None:
        async with httpx.AsyncClient(
            base_url=self.base_url, timeout=20.0, trust_env=False,
        ) as client:
            response = await client.delete(
                f"/internal/browser/sessions/{session_id}", headers=self._headers(),
            )
            response.raise_for_status()

    async def execute_action(self, session_id: str, action: dict[str, Any],
                             tenant_id: str | None = None) -> dict[str, Any]:
        async with httpx.AsyncClient(
            base_url=self.base_url, timeout=60.0, trust_env=False,
        ) as client:
            response = await client.post(
                f"/internal/browser/sessions/{session_id}/actions",
                json={"tenant_id": tenant_id, "action": action},
                headers=self._headers(),
            )
            response.raise_for_status()
            return response.json()

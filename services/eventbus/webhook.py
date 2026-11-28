"""n8n / 通用 Webhook 投递器。

把 outbox 信封原样 POST 给外部自动化平台（n8n、Zapier 或自建网关）。
事件类型放在请求头里，接收端无需解析消息体即可路由。
"""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx

logger = logging.getLogger("ipx.eventbus.webhook")


class WebhookPublisher:
    """带超时与状态码校验的 JSON Webhook 客户端。"""

    def __init__(
        self,
        url: str,
        *,
        client: httpx.Client | None = None,
        timeout: float = 5.0,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        if not url.strip():
            raise ValueError("webhook URL is required")
        self.url = url.strip()
        self._client = client
        self._timeout = timeout
        self._extra_headers = dict(extra_headers or {})

    def publish(self, queue: str, body: bytes, message_id: str) -> None:
        payload: Any
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {"raw": body.decode("utf-8", "replace")}
        event_type = ""
        if isinstance(payload, dict):
            event_type = str(payload.get("type") or "")
        headers = {
            "Content-Type": "application/json",
            "X-IPX-Message-Id": message_id,
            "X-IPX-Event-Type": event_type or queue,
            **self._extra_headers,
        }
        owns_client = self._client is None
        client = self._client or httpx.Client(timeout=self._timeout)
        try:
            response = client.post(self.url, json=payload, headers=headers)
            if not 200 <= response.status_code < 300:
                raise RuntimeError(f"webhook returned HTTP {response.status_code}")
        finally:
            if owns_client:
                client.close()

    def close(self) -> None:
        """与 Rabbit/Kafka publisher 的接口保持一致。"""

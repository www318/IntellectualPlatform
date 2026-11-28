from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

logger = logging.getLogger("ipx.model_gateway")


@dataclass(frozen=True)
class ChatResult:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0


class ChatClient(Protocol):
    model: str

    def complete(self, messages: list[dict[str, str]], *, temperature: float = 0.2, max_tokens: int = 800) -> ChatResult: ...


class OpenAIChatClient:
    """Minimal OpenAI-compatible chat client (OpenAI, Ark, vLLM, Ollama proxies)."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 20.0, max_retries: int = 2) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries

    def complete(self, messages: list[dict[str, str]], *, temperature: float = 0.2, max_tokens: int = 800) -> ChatResult:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body = {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        started = time.monotonic()
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    response = client.post(f"{self.base_url}/chat/completions", headers=headers, json=body)
                if response.status_code in {429, 500, 502, 503, 504}:
                    raise RuntimeError(f"model gateway returned HTTP {response.status_code}")
                response.raise_for_status()
                payload = response.json()
                choice = (payload.get("choices") or [{}])[0]
                text = ((choice.get("message") or {}).get("content") or "").strip()
                usage = payload.get("usage") or {}
                return ChatResult(
                    text=text,
                    model=str(payload.get("model") or self.model),
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    completion_tokens=int(usage.get("completion_tokens") or 0),
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
            except Exception as error:
                last_error = error
                if attempt >= self.max_retries:
                    break
                time.sleep(0.5 * (2 ** attempt))
        raise RuntimeError(f"model gateway request failed: {last_error}")


def is_configured() -> bool:
    return bool(os.getenv("IPX_CHAT_BASE_URL", "").strip() and os.getenv("IPX_CHAT_MODEL", "").strip())


_CLIENT: ChatClient | None = None


def get_chat_client() -> ChatClient | None:
    global _CLIENT
    if _CLIENT is None and is_configured():
        _CLIENT = OpenAIChatClient(
            os.getenv("IPX_CHAT_BASE_URL", ""),
            os.getenv("IPX_CHAT_API_KEY", ""),
            os.getenv("IPX_CHAT_MODEL", ""),
            timeout=float(os.getenv("IPX_CHAT_TIMEOUT", "20")),
            max_retries=int(os.getenv("IPX_CHAT_MAX_RETRIES", "2")),
        )
    return _CLIENT


def reset_chat_client() -> None:
    global _CLIENT
    _CLIENT = None

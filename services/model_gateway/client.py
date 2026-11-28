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

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 20.0,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries
        self.transport = transport

    def complete(self, messages: list[dict[str, str]], *, temperature: float = 0.2, max_tokens: int = 800) -> ChatResult:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body = {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        started = time.monotonic()
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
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


class FallbackChatClient:
    """按顺序尝试主模型与备用模型，全部失败才抛错。

    LiteLLM 网关自身也能做路由与重试；这一层负责平台侧的主备切换，使模型
    不可用时回答链路仍能继续，而不是直接退回摘录模式。
    """

    def __init__(self, clients: list[ChatClient]) -> None:
        if not clients:
            raise ValueError("at least one chat client is required")
        self.clients = clients
        self.model = clients[0].model

    def complete(self, messages: list[dict[str, str]], *, temperature: float = 0.2, max_tokens: int = 800) -> ChatResult:
        last_error: Exception | None = None
        for client in self.clients:
            try:
                return client.complete(messages, temperature=temperature, max_tokens=max_tokens)
            except Exception as error:
                last_error = error
                logger.warning("model %s failed; trying the next provider: %s", getattr(client, "model", ""), error)
        raise RuntimeError(f"all model gateway providers failed: {last_error}")


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


def provider_chain() -> list[dict[str, str]]:
    """按 provider 配置返回主模型 + 备用模型；未配置时返回空列表。"""
    provider = _env("IPX_LLM_PROVIDER").lower()
    if provider == "litellm" or (not provider and _env("IPX_LITELLM_BASE_URL")):
        base_url = _env("IPX_LITELLM_BASE_URL") or "http://litellm:4000/v1"
        api_key = _env("IPX_LITELLM_API_KEY") or _env("IPX_CHAT_API_KEY")
        primary = _env("IPX_LITELLM_MODEL") or _env("IPX_CHAT_MODEL")
    else:
        base_url = _env("IPX_CHAT_BASE_URL")
        api_key = _env("IPX_CHAT_API_KEY")
        primary = _env("IPX_CHAT_MODEL")
    if not base_url or not primary:
        return []
    chain = [{"base_url": base_url, "api_key": api_key, "model": primary}]
    for model in (item.strip() for item in _env("IPX_LLM_FALLBACK_MODELS").split(",")):
        if model and model != primary:
            chain.append({"base_url": base_url, "api_key": api_key, "model": model})
    return chain


def is_configured() -> bool:
    return bool(provider_chain())


_CLIENT: ChatClient | None = None


def get_chat_client() -> ChatClient | None:
    global _CLIENT
    if _CLIENT is None:
        chain = provider_chain()
        if chain:
            clients = [
                OpenAIChatClient(
                    item["base_url"],
                    item["api_key"],
                    item["model"],
                    timeout=float(os.getenv("IPX_CHAT_TIMEOUT", "20")),
                    max_retries=int(os.getenv("IPX_CHAT_MAX_RETRIES", "2")),
                )
                for item in chain
            ]
            _CLIENT = clients[0] if len(clients) == 1 else FallbackChatClient(clients)
    return _CLIENT


def reset_chat_client() -> None:
    global _CLIENT
    _CLIENT = None

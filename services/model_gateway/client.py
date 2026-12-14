from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass
from typing import AsyncIterator, Protocol

import httpx

from services.model_gateway import call_control

logger = logging.getLogger("ipx.model_gateway")


@dataclass(frozen=True)
class ChatResult:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    latency_ms: int = 0
    #: 模型返回的思考过程（DeepSeek 的 ``reasoning_content``）；不支持时为空。
    reasoning: str = ""
    #: ``length`` 表示输出撞上 max_tokens 被截断：调用方必须显式处理。
    finish_reason: str = ""


class ChatClient(Protocol):
    model: str

    def complete(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None) -> ChatResult: ...

    def stream(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        stats: dict | None = None,
    ) -> AsyncIterator[str]:
        """Yield the answer as it is produced.

        ``stats`` is filled with the model name and token counts once the
        stream ends, so the caller can record usage without owning the
        transport.
        """
        ...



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
        temperature: float = 0.2,
        max_tokens: int = 800,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries
        self.transport = transport
        self.temperature = temperature
        self.max_tokens = max_tokens

    def complete(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None) -> ChatResult:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
        }
        started = time.monotonic()
        last_error: Exception | None = None
        logical_id = uuid.uuid4().hex
        for attempt in range(self.max_retries + 1):
            claim = call_control.claim_model_request(
                f"complete:{logical_id}:{attempt}", model=self.model,
            )
            try:
                with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
                    response = client.post(f"{self.base_url}/chat/completions", headers=headers, json=body)
                if response.status_code in {429, 500, 502, 503, 504}:
                    raise RuntimeError(f"model gateway returned HTTP {response.status_code}")
                if response.status_code >= 400:
                    # A bare "400 Bad Request" hides the parameter the provider
                    # rejected; keep the body in the error so it is diagnosable.
                    raise RuntimeError(
                        f"model gateway returned HTTP {response.status_code}: "
                        f"{response.text[:500]}"
                    )
                payload = response.json()
                choice = (payload.get("choices") or [{}])[0]
                message = choice.get("message") or {}
                text = (message.get("content") or "").strip()
                reasoning = str(message.get("reasoning_content") or "").strip()
                usage = payload.get("usage") or {}
                prompt_details = usage.get("prompt_tokens_details") or {}
                completion_details = usage.get("completion_tokens_details") or {}
                if claim is not None:
                    claim.finish("completed")
                return ChatResult(
                    text=text,
                    model=str(payload.get("model") or self.model),
                    finish_reason=str(choice.get("finish_reason") or ""),
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    completion_tokens=int(usage.get("completion_tokens") or 0),
                    cached_input_tokens=int(prompt_details.get("cached_tokens") or 0),
                    reasoning_tokens=int(completion_details.get("reasoning_tokens") or 0),
                    latency_ms=int((time.monotonic() - started) * 1000),
                    reasoning=reasoning,
                )
            except call_control.ModelCallDenied:
                raise
            except Exception as error:
                if claim is not None:
                    claim.finish(call_control.failure_status(error), str(error)[:500])
                last_error = error
                if attempt >= self.max_retries:
                    break
                time.sleep(0.5 * (2 ** attempt))
        raise RuntimeError(f"model gateway request failed: {last_error}")

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        stats: dict | None = None,
    ) -> AsyncIterator[str]:
        """Stream the answer token by token from an OpenAI-compatible endpoint.

        The blocking ``complete`` above stays the default: most callers want
        the whole answer at once. This path exists for the streaming workbench,
        where the user should see the answer being written.
        """
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
            "stream": True,
        }
        started = time.monotonic()
        claim = call_control.claim_model_request(
            f"stream:{uuid.uuid4().hex}", model=self.model,
        )
        completed = False
        saw_terminal = False
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                async with client.stream("POST", f"{self.base_url}/chat/completions", headers=headers, json=body) as response:
                    if response.status_code in {429, 500, 502, 503, 504}:
                        raise RuntimeError(f"model gateway returned HTTP {response.status_code}")
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        payload = line[len("data:"):].strip()
                        if payload == "[DONE]":
                            saw_terminal = True
                            break
                        try:
                            chunk = json.loads(payload)
                        except json.JSONDecodeError:
                            continue
                        if stats is not None:
                            _absorb_stream_stats(chunk, stats)
                        choices = chunk.get("choices") or [{}]
                        if any(isinstance(choice, dict) and choice.get("finish_reason") for choice in choices):
                            saw_terminal = True
                        delta = (choices[0].get("delta") or {}).get("content")
                        if delta:
                            yield str(delta)
            if not saw_terminal:
                # A TCP/HTTP close after a few deltas is not a finished answer.
                # Treating this as success would mark the run completed with a
                # truncated reply and schedule follow-up (paid) work on it.
                raise RuntimeError("model gateway stream ended before completion")
            completed = True
            if stats is not None:
                stats.setdefault("model", self.model)
                stats["latency_ms"] = int((time.monotonic() - started) * 1000)
        except call_control.ModelCallDenied:
            raise
        except Exception as error:
            if claim is not None:
                claim.finish(call_control.failure_status(error), str(error)[:500])
            raise
        finally:
            # A claim is never refunded: a closed/broken stream may already
            # have consumed provider tokens, so only its outcome is recorded.
            if claim is not None and not completed:
                claim.finish("failed", "stream closed before completion")
        if claim is not None:
            claim.finish("completed")


def _absorb_stream_stats(chunk: dict, stats: dict) -> None:
    """Collect the model name and token counts a streaming chunk carries.

    Only the last chunk of a stream reports usage, and only when the provider
    is asked for it; missing fields are simply left alone.
    """
    if chunk.get("model"):
        stats["model"] = str(chunk["model"])
    choices = chunk.get("choices") or []
    if choices and isinstance(choices[0], dict) and choices[0].get("finish_reason"):
        stats["finish_reason"] = str(choices[0]["finish_reason"])
    usage = chunk.get("usage")
    if isinstance(usage, dict):
        stats["prompt_tokens"] = int(usage.get("prompt_tokens") or 0)
        stats["completion_tokens"] = int(usage.get("completion_tokens") or 0)
        prompt_details = usage.get("prompt_tokens_details") or {}
        completion_details = usage.get("completion_tokens_details") or {}
        stats["cached_input_tokens"] = int(prompt_details.get("cached_tokens") or 0)
        stats["reasoning_tokens"] = int(completion_details.get("reasoning_tokens") or 0)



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

    def complete(self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None) -> ChatResult:
        last_error: Exception | None = None
        for index, client in enumerate(self.clients):
            if index and not call_control.fallback_allowed():
                raise RuntimeError(
                    "model gateway request failed; fallback is not allowed by this authorization: "
                    f"{last_error}"
                )
            try:
                return client.complete(messages, temperature=temperature, max_tokens=max_tokens)
            except call_control.ModelCallDenied:
                raise
            except Exception as error:
                last_error = error
                logger.warning("model %s failed; trying the next provider: %s", getattr(client, "model", ""), error)
        raise RuntimeError(f"all model gateway providers failed: {last_error}")

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        stats: dict | None = None,
    ) -> AsyncIterator[str]:
        """Stream from the first provider that works.

        A provider that fails *before* producing anything hands over to the
        next one. A failure *after* some text was already sent is raised
        instead: falling back mid-answer would show the user two overlapping
        answers.
        """
        last_error: Exception | None = None
        for index, client in enumerate(self.clients):
            if index and not call_control.fallback_allowed():
                raise RuntimeError(
                    "model gateway request failed; fallback is not allowed by this authorization: "
                    f"{last_error}"
                )
            produced = False
            try:
                async for chunk in client.stream(messages, temperature=temperature, max_tokens=max_tokens, stats=stats):
                    produced = True
                    yield chunk
                return
            except call_control.ModelCallDenied:
                raise
            except Exception as error:
                if produced:
                    raise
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


def _profile_params(value: object) -> dict:
    """Read a Model Profile's params column, whatever shape it comes back in."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def profile_client(
    db,
    tenant_id: str,
    profile_id: str,
    *,
    timeout: float | None = None,
    max_retries: int | None = None,
) -> ChatClient | None:
    """Build the chat client of one Model Profile.

    A Profile carries the model name; its Provider carries the endpoint and the
    *name* of the environment variable that holds the key — the key itself never
    enters the database. ``None`` means "this Profile cannot be called": the
    caller then keeps the platform default model instead of failing the run.
    """
    try:
        row = db.execute(
            "SELECT p.model AS model, p.params_json AS params_json, "
            "v.base_url AS base_url, v.auth_ref AS auth_ref "
            "FROM model_profiles p "
            "JOIN model_providers v ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
            "WHERE p.id=? AND p.tenant_id=?",
            (profile_id, tenant_id),
        ).fetchone()
    except Exception:  # noqa: BLE001 - 模型目录不可用时退回平台默认模型
        logger.warning("model profile %s cannot be read; keeping the default model", profile_id)
        return None
    if not row:
        return None
    model = str(row["model"] or "").strip()
    if not model:
        logger.warning("model profile %s has no model name; keeping the default model", profile_id)
        return None
    base_url = str(row["base_url"] or "").strip() or _env("IPX_CHAT_BASE_URL")
    if not base_url:
        logger.warning("model profile %s has no endpoint; keeping the default model", profile_id)
        return None
    auth_ref = str(row["auth_ref"] or "").strip()
    api_key = os.getenv(auth_ref, "").strip() if auth_ref else ""
    if auth_ref and not api_key:
        logger.warning("model profile %s references %s but that variable is empty", profile_id, auth_ref)
    params = _profile_params(row["params_json"])
    temperature = params.get("temperature")
    max_tokens = params.get("max_tokens")
    return OpenAIChatClient(
        base_url,
        api_key,
        model,
        timeout=float(os.getenv("IPX_CHAT_TIMEOUT", "20")) if timeout is None else timeout,
        max_retries=int(os.getenv("IPX_CHAT_MAX_RETRIES", "2")) if max_retries is None else max_retries,
        temperature=float(temperature) if isinstance(temperature, (int, float)) else 0.2,
        max_tokens=int(max_tokens) if isinstance(max_tokens, (int, float)) else 800,
    )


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
